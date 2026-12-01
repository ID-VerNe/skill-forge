"""The picker server must survive idle connections.

Chrome parks a preconnect socket without sending a request. With a
single-threaded, timeout-less server the accept loop sat inside that read
forever: the page could not fetch its own CSS and /api/health timed out after
3066 ms (measured against the shipped build, issue #87). These tests pin down
the properties that prevent it from coming back, plus the two races that
threading introduced: two selections writing the same directory, and the store
being closed while a handler still queries it.
"""

import json
import socket
import socketserver
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import palette_export as px  # noqa: E402
import palette_picker as pp  # noqa: E402
from httpfixture import serving, wait_for  # noqa: E402
from picker_store import Store  # noqa: E402


def idle_connections(server, count=3):
    """Open sockets that start a request and never finish it.

    The request line is complete but the terminating blank line never arrives,
    which leaves the handler blocked while parsing headers — exactly what a
    preconnect does, minus the TCP handshake only.
    """
    socks = []
    for _ in range(count):
        sock = socket.create_connection(server.server_address, timeout=5)
        sock.sendall(b"GET /style.css HTTP/1.1\r\nHost: 127.0.0.1\r\n")
        socks.append(sock)
    return socks


class ConcurrencyTest(unittest.TestCase):
    def _server(self, tmp):
        store = Store(Path(tmp) / "picker.db")
        state = {"palettes": pp.load_palettes(),
                 "args": {"use": "docs", "mode": "auto", "name": "t", "brand": None}}
        server = pp.PickerServer(("127.0.0.1", 0), pp.Handler, state, store,
                                 Path(tmp) / "out")
        return server, store

    def test_idle_connections_do_not_block_health(self):
        with tempfile.TemporaryDirectory() as tmp:
            server, store = self._server(tmp)
            with serving(server, store.close):
                socks = idle_connections(server)
                try:
                    time.sleep(0.2)  # let the server accept and block on them
                    started = time.perf_counter()
                    with urllib.request.urlopen(
                            f"http://127.0.0.1:{server.server_port}/api/health",
                            timeout=5) as response:
                        self.assertEqual(response.status, 200)
                        self.assertEqual(json.loads(response.read()), {"ok": True})
                    elapsed = time.perf_counter() - started
                    self.assertLess(
                        elapsed, 1.0,
                        f"/api/health took {elapsed:.2f}s behind {len(socks)} idle peers")
                finally:
                    for sock in socks:
                        sock.close()

    def test_server_is_threaded_and_bounds_reads(self):
        # Guards against reverting either half of the fix: threads alone leave
        # a wedged worker alive forever, a timeout alone still serves one
        # connection at a time, so a stalled upload blocks every other request.
        #
        # Asserted structurally on purpose. A behavioural version would have to
        # install its own short timeout to stay fast, and that version passes on
        # the unfixed build too — it proves settimeout() works, not that the
        # picker calls it. The shipped value is 10s, far too slow to wait out.
        self.assertTrue(issubclass(pp.PickerServer, socketserver.ThreadingMixIn),
                        "PickerServer must serve connections concurrently")
        self.assertIsNotNone(pp.Handler.timeout, "Handler.timeout bounds rfile.readline()")
        self.assertGreater(pp.Handler.timeout, 0)

    def test_concurrent_selects_do_not_interleave(self):
        """Two selections must not write the five files over each other.

        Threads made this reachable: without the select lock both handlers run
        write_exports() into the same directory, and a client can be handed a
        selection.json from one palette next to a tokens.css from another.
        """
        write_exports = px.write_exports

        def delayed_write(out_dir, selection, gate):
            time.sleep(0.3)            # widen the window the lock has to close
            return write_exports(out_dir, selection, gate)

        with tempfile.TemporaryDirectory() as tmp:
            server, store = self._server(tmp)
            out = server.out_dir
            statuses = []
            with serving(server, store.close):
                with mock.patch.object(px, "write_exports", delayed_write):
                    barrier = threading.Barrier(2)

                    def post(palette_id):
                        request = urllib.request.Request(
                            f"http://127.0.0.1:{server.server_port}/api/select",
                            data=json.dumps({"paletteId": palette_id,
                                             "mode": "pair",
                                             "name": palette_id}).encode(),
                            headers={"Content-Type": "application/json"})
                        barrier.wait()
                        try:
                            with urllib.request.urlopen(request, timeout=15) as response:
                                statuses.append(response.status)
                        except urllib.error.HTTPError as exc:
                            statuses.append(exc.code)

                    threads = [threading.Thread(target=post, args=(pid,))
                               for pid in ("01", "07")]
                    for thread in threads:
                        thread.start()
                    for thread in threads:
                        thread.join(timeout=15)
                schemes = len(store.list_schemes())
                selection = json.loads(
                    (out / "selection.json").read_text(encoding="utf-8"))
                css = (out / "tokens.css").read_text(encoding="utf-8")

            self.assertEqual(sorted(statuses), [200, 503], statuses)
            self.assertEqual(schemes, 1, "only the winner may reach the database")
            self.assertIn(f"--primary: {selection['tokens']['light']['primary']};", css)

    def test_drain_sees_in_flight_requests(self):
        """drain() is what keeps store.close() away from a running handler."""
        gate = px.evaluate_gate

        def slow_gate(selection, standard="AAA"):
            time.sleep(0.4)
            return gate(selection, standard)

        with tempfile.TemporaryDirectory() as tmp:
            server, store = self._server(tmp)
            with serving(server, store.close):
                with mock.patch.object(px, "evaluate_gate", slow_gate):
                    request = urllib.request.Request(
                        f"http://127.0.0.1:{server.server_port}/api/preview",
                        data=b'{"paletteId":"07","mode":"pair"}',
                        headers={"Content-Type": "application/json"})
                    worker = threading.Thread(
                        target=lambda: urllib.request.urlopen(request, timeout=10).close())
                    worker.start()
                    time.sleep(0.1)          # let the server pick the request up
                    self.assertFalse(server.drain(0.05),
                                     "a request being served must hold drain()")
                    worker.join(timeout=10)
                    self.assertTrue(server.drain(2.0),
                                    "drain() must clear once the request finishes")

    def test_accept_loop_notices_shutdown(self):
        """Mirrors main(): the flag is set by a worker, the loop must wake up."""
        with tempfile.TemporaryDirectory() as tmp:
            server, store = self._server(tmp)
            try:
                def serve():
                    while not server.pending_shutdown:
                        server.handle_request()

                thread = threading.Thread(target=serve, daemon=True)
                thread.start()
                request = urllib.request.Request(
                    f"http://127.0.0.1:{server.server_port}/api/select",
                    data=b'{"paletteId":"07","mode":"pair"}',
                    headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(request, timeout=10) as response:
                    self.assertEqual(response.status, 200)
                self.assertTrue(wait_for(lambda: server.pending_shutdown),
                                "select must flag the session for shutdown")
                thread.join(timeout=2.0)
                self.assertFalse(
                    thread.is_alive(),
                    "accept loop stuck in accept(); PickerServer.timeout must bound it")
            finally:
                server.server_close()
                store.close()


if __name__ == "__main__":
    unittest.main()
