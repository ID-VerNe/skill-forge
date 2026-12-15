#!/usr/bin/env python3
"""CLI entry point for the palette picker.

Zero external dependencies: stdlib argparse + http.server + sqlite3.

    python scripts/palette_picker.py --out ./color-tokens
    python scripts/palette_picker.py --no-ui --palette steel-sky --out ./color-tokens

The interactive mode serves a local page, waits for POST /api/select, writes
selection.json, records the choice in SQLite, then exits.
"""

from __future__ import annotations

import argparse
import json
import math
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import re  # noqa: E402

import colour_ops  # noqa: E402
import extract_palettes as ep  # noqa: E402
import palette_export as px  # noqa: E402
import palette_forge as pf  # noqa: E402
from picker_store import Store  # noqa: E402

WEB = ROOT / "web"
DEFAULT_DB = ROOT / ".data" / "picker.db"
DEFAULT_PORT = 8765
MAX_BODY = 64 * 1024
# A browser preconnect parks a socket without sending a request. Nothing in
# BaseHTTPRequestHandler bounds rfile.readline() unless the handler declares a
# timeout (setup() only calls settimeout() when it is not None), so an idle
# socket would otherwise pin a thread until the process dies.
CLIENT_READ_TIMEOUT = 10
# main() re-checks pending_shutdown between accepts, and that flag is set by a
# worker thread. Without a bound on accept() the loop would sleep through it.
ACCEPT_POLL = 0.5
# Set from --verbose in main(). Kept module-level because both the handler's
# access log and the server's error hook need it, and reading sys.argv instead
# would ignore main(argv=...).
VERBOSE = False


class BadRequest(ValueError):
    """Malformed /api/select payload."""


def _validate_tweaks(raw: Any) -> dict[str, float]:
    tweaks = {} if raw is None else raw
    if not isinstance(tweaks, dict) or not all(
            k in ("lightness", "hue") and not isinstance(v, bool)
            and isinstance(v, (int, float)) and math.isfinite(v)
            for k, v in tweaks.items()):
        raise BadRequest("tweaks only accept finite numbers for lightness and hue")
    if abs(tweaks.get("lightness", 0)) > colour_ops.MAX_L_DELTA:
        raise BadRequest(f"lightness must be within +/-{colour_ops.MAX_L_DELTA}")
    if abs(tweaks.get("hue", 0)) > colour_ops.MAX_H_DELTA:
        raise BadRequest(f"hue must be within +/-{colour_ops.MAX_H_DELTA}")
    return tweaks


def _validate_hex_opt(value: Any, label: str) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise BadRequest(f"{label} must be #RRGGBB")
    return value.upper()


def normalize_body(body: dict, palette: dict, cli_args: dict) -> dict:
    """Validate and normalise a POST body. Raises BadRequest on bad input."""
    if not isinstance(body, dict):
        raise BadRequest("body must be an object")

    mode = body.get("mode", cli_args.get("mode", "auto"))
    if mode == "auto":
        mode = palette["preferredMode"]
    if mode not in ("light", "dark", "pair"):
        raise BadRequest("invalid mode")

    name = body.get("name") or cli_args.get("name") or "untitled"
    if not isinstance(name, str) or not name.strip() or len(name) > 80:
        raise BadRequest("name must be 1-80 characters")

    allowed_roles = set(ep.ROLE_ORDER)

    locks = body.get("locks") or []
    if not isinstance(locks, list) or not all(
            isinstance(x, str) and x in allowed_roles for x in locks):
        raise BadRequest("locks must be a list of role names")

    # S5: tweaks are exactly the two exposed sliders. Anything else
    # (role keys, chroma, NaN) is rejected rather than silently ignored.
    tweaks = _validate_tweaks(body.get("tweaks"))

    brand = _validate_hex_opt(body.get("brandHex", cli_args.get("brand")), "brandHex")

    slot_sources = body.get("slotSources") or {}
    if not isinstance(slot_sources, dict) or not all(
            role in allowed_roles and isinstance(src, str)
            for role, src in slot_sources.items()):
        raise BadRequest("slotSources must map role names to palette ids")

    return {
        "name": name.strip(), "mode": mode, "locks": locks,
        "tweaks": tweaks, "brandHex": brand, "slotSources": slot_sources,
        "standard": px.normalize_standard(body.get("standard")),
        "override": bool(body.get("override", False)),
    }


def find_port(start: int, attempts: int = 5) -> int:
    """Return the first bindable port in [start, start+attempts-1]."""
    for port in range(start, start + attempts):
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise SystemExit(f"no free port in [{start}, {start + attempts - 1}]")


def load_palettes() -> list[dict]:
    path = ROOT / "references" / "palettes.json"
    if not path.exists():
        raise SystemExit("references/palettes.json is missing - run extract_palettes.py")
    return json.loads(path.read_text(encoding="utf-8"))["palettes"]


def resolve(palette: dict, mode: str, tweaks: dict | None,
            brand: str | None) -> tuple[dict, dict, list[float], bool]:
    """Rebuild roles+contrast after optional brand re-ramp and L/H tweaks."""
    modes = [mode] if mode != "pair" else ["light", "dark"]
    stops = [s["hex"] for s in palette["stops"]]
    delta_e: list[float] = []
    clamped = False
    if brand:
        stops, delta_e, was_clamped = colour_ops.rebrand(stops, brand)
        clamped = clamped or was_clamped
    if tweaks and (tweaks.get("lightness") or tweaks.get("hue")):
        stops, was_clamped = colour_ops.apply_tweaks(
            stops, tweaks.get("lightness", 0), tweaks.get("hue", 0))
        clamped = clamped or was_clamped

    tokens, contrast = {}, {}
    for m in modes:
        payload = ep.derive(stops, m)
        tokens[m] = payload["roles"]
        contrast[m] = ep.measured_contrast(payload)
    return tokens, contrast, delta_e, clamped


def apply_slot_sources(tokens: dict, slot_sources: dict,
                       lookup: dict) -> dict:
    """Overlay roles borrowed from other palettes (S3 slot swapping).

    Mirrors the browser's effectiveRoles(): only the named role is replaced,
    with no cascade to paired roles. Contrast must be recomputed afterwards.
    """
    if not slot_sources:
        return tokens
    out = {m: dict(roles) for m, roles in tokens.items()}
    for mode, roles in out.items():
        for role, src_id in slot_sources.items():
            src = lookup.get(src_id)
            if not src or role not in roles:
                continue
            src_roles = ((src.get("tokens") or {}).get(mode) or {}).get("roles") or {}
            if role in src_roles:
                roles[role] = src_roles[role]
    return out


def make_selection(palette: dict, mode: str, name: str, use: str,
                   brand: str | None = None, tweaks: dict | None = None,
                   locks: list[str] | None = None,
                   slot_sources: dict | None = None,
                   palettes: list[dict] | None = None) -> dict[str, Any]:
    """Build the contract shared by UI and headless modes.

    ``palettes`` is needed to resolve borrowed roles in ``slot_sources``; when
    omitted the overlay is skipped (headless callers pass the full library).
    """
    tokens, contrast, delta_e, clamped = resolve(palette, mode, tweaks, brand)
    if slot_sources and palettes:
        lookup = {p["id"]: p for p in palettes}
        tokens = apply_slot_sources(tokens, slot_sources, lookup)
        contrast = {m: ep.measured_contrast({"roles": r})
                    for m, r in tokens.items()}
    return {
        "schemaVersion": 1,
        "name": name,
        "use": use,
        "palette": {"id": palette["id"], "slug": palette["slug"], "name": palette["name"]},
        "sourceStops": palette["stops"],
        "mode": mode,
        "locks": locks or [],
        "slotSources": slot_sources or {},
        "tweaks": tweaks or {},
        "brand": {"hex": brand, "applied": bool(brand)} if brand else None,
        "deltaE": delta_e,
        "deltaEMethod": "oklab-euclidean",
        "gamutClamped": clamped,
        "tokens": tokens,
        "contrast": contrast,
        "gradient": palette["gradient"],
        "outputs": [],
        "createdAt": __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc).astimezone().isoformat(timespec="seconds"),
    }


def _forge_stops(cand: dict) -> list[dict[str, str]]:
    light = cand["tokens"]["light"]
    return [
        {"step": "bg", "hex": light["bg"]},
        {"step": "surface-2", "hex": light["surface-2"]},
        {"step": "primary", "hex": light["primary"]},
        {"step": "accent", "hex": light["accent"]},
        {"step": "support", "hex": light["support"]},
    ]


def _apply_forge_tweaks(primary: str, accent: str | None,
                        tweaks: dict[str, float]) -> tuple[str, str | None, list[float], bool]:
    if not tweaks or (not tweaks.get("lightness") and not tweaks.get("hue")):
        return primary, accent, [], False
    inputs = [primary] + ([accent] if accent else [])
    shifted, clamped = colour_ops.apply_tweaks(
        inputs, tweaks.get("lightness", 0), tweaks.get("hue", 0))
    deltas = [round(colour_ops.delta_e_ok(orig, new), 2)
              for orig, new in zip(inputs, shifted)]
    return shifted[0], (shifted[1] if accent else None), deltas, clamped


def forge_candidates_payload(primary: str | None, accent: str | None,
                             brand_policy: str = pf.DEFAULT_BRAND_POLICY,
                             tweaks: dict[str, float] | None = None,
                             count: int = 8) -> dict[str, Any]:
    raw_primary = primary or pf.DEFAULT_PRIMARY
    eff_primary, eff_accent, deltas, clamped = _apply_forge_tweaks(
        raw_primary, accent, tweaks or {})
    payload = pf.generate(eff_primary, eff_accent, count,
                          brand_policy=brand_policy)
    for cand in payload["candidates"]:
        cand["stops"] = _forge_stops(cand)
        cand["preferredMode"] = "light"
    payload["deltaE"] = deltas
    payload["deltaEMethod"] = "oklab-euclidean"
    payload["gamutClamped"] = clamped
    return payload


def make_forge_selection(body: dict, cli_args: dict,
                         palettes: list[dict] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    palette_id = str(body.get("paletteId", ""))
    key = palette_id.removeprefix("forge-")
    recipe = next((r for r in pf.RECIPES if r[0] == key), None)
    if recipe is None:
        raise BadRequest(f"unknown forge recipe: {palette_id}")

    forge_cfg = body.get("forge") or {}
    if not isinstance(forge_cfg, dict):
        raise BadRequest("forge must be an object")

    raw_primary = _validate_hex_opt(
        body.get("brandHex") or forge_cfg.get("primary") or cli_args.get("brand"),
        "primary") or pf.DEFAULT_PRIMARY
    raw_accent = _validate_hex_opt(forge_cfg.get("accent"), "accent")
    brand_policy = forge_cfg.get("brandPolicy") or pf.DEFAULT_BRAND_POLICY
    if brand_policy not in pf.BRAND_POLICIES:
        raise BadRequest(f"invalid brandPolicy: {brand_policy!r}")

    mode = body.get("mode", cli_args.get("mode", "auto"))
    if mode == "auto":
        mode = "light"
    if mode not in ("light", "dark", "pair"):
        raise BadRequest("invalid mode")

    name = body.get("name") or cli_args.get("name") or "untitled"
    if not isinstance(name, str) or not name.strip() or len(name) > 80:
        raise BadRequest("name must be 1-80 characters")

    tweaks = _validate_tweaks(body.get("tweaks"))
    allowed_roles = set(pf.ROLES)
    locks = body.get("locks") or []
    if not isinstance(locks, list) or not all(
            isinstance(x, str) and x in allowed_roles for x in locks):
        raise BadRequest("locks must be a list of role names")

    slot_sources = body.get("slotSources") or {}
    if not isinstance(slot_sources, dict) or not all(
            role in allowed_roles and isinstance(src, str)
            for role, src in slot_sources.items()):
        raise BadRequest("slotSources must map role names to palette ids")

    standard = px.normalize_standard(body.get("standard"))
    override = bool(body.get("override", False))

    eff_primary, eff_accent, deltas, clamped = _apply_forge_tweaks(
        raw_primary, raw_accent, tweaks)
    accent_derived = eff_accent is None
    if accent_derived:
        eff_accent = pf.derive_accent(eff_primary)

    cand = pf.build_candidate(eff_primary, eff_accent, recipe,
                              brand_policy=brand_policy)
    cand["id"] = palette_id
    cand["slug"] = palette_id

    modes = ["light", "dark"] if mode == "pair" else [mode]
    tokens = {m: cand["tokens"][m] for m in modes}
    status = {m: cand["status"][m] for m in modes}
    status_on = {m: cand["statusOn"][m] for m in modes}
    if slot_sources:
        lookup = {p["id"]: p for p in (palettes or [])}
        recipes_by_key = {r[0]: r for r in pf.RECIPES}
        for src_id in slot_sources.values():
            if src_id in lookup:
                continue
            if src_id.startswith("forge-"):
                src_key = src_id.removeprefix("forge-")
                src_recipe = recipes_by_key.get(src_key)
                if src_recipe is not None:
                    src_cand = pf.build_candidate(eff_primary, eff_accent, src_recipe,
                                                  brand_policy=brand_policy)
                    lookup[src_id] = {
                        "id": src_id,
                        "tokens": {m: {"roles": src_cand["tokens"][m]} for m in modes},
                    }
                    continue
            raise BadRequest("slotSources references an unknown palette")
        tokens = apply_slot_sources(tokens, slot_sources, lookup)
    contrast = {m: ep.measured_contrast({"roles": r}) for m, r in tokens.items()}
    light_roles = cand["tokens"]["light"]

    selection = {
        "schemaVersion": 1,
        "name": name.strip(),
        "use": cli_args.get("use", "dashboard"),
        "palette": {"id": palette_id, "slug": palette_id, "name": cand["name"]},
        "sourceStops": [],
        "mode": mode,
        "locks": locks,
        "slotSources": slot_sources,
        "tweaks": tweaks,
        "brand": {"hex": raw_primary, "applied": True,
                  "accent": eff_accent, "policy": brand_policy},
        "deltaE": deltas,
        "deltaEMethod": "oklab-euclidean",
        "gamutClamped": clamped,
        "tokens": tokens,
        "status": status,
        "statusOn": status_on,
        "contrast": contrast,
        "statusContrast": {m: cand["statusContrast"][m] for m in modes},
        "gradient": pf.candidate_gradient(light_roles),
        "outputs": [],
        "createdAt": __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc).astimezone().isoformat(timespec="seconds"),
        "generator": {
            "primary": raw_primary,
            "accent": eff_accent,
            "accentDerived": accent_derived,
            "brandPolicy": brand_policy,
            "recipe": cand["axes"],
        },
    }
    fields = {
        "name": name.strip(), "mode": mode, "locks": locks,
        "tweaks": tweaks, "brandHex": raw_primary, "slotSources": slot_sources,
        "standard": standard, "override": override,
    }
    return selection, fields


def write_selection(out_dir: Path, selection: dict) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "selection.json"
    path.write_text(json.dumps(selection, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
    return path


class PickerServer(ThreadingHTTPServer):
    """Threaded so one wedged connection cannot stall every later request.

    The handler speaks HTTP/1.0, so a response closes its connection and
    finished requests never queue behind each other. What does block is a
    connection that never completes a request -- a browser preconnect, or a
    client that stalls before sending its body. Single-threaded, that one socket
    owned the accept loop until the read timed out, and with no timeout at all
    it owned it forever. A thread per connection confines the damage to that
    connection; the timeouts below decide when to give up on it.
    """

    allow_reuse_address = True
    timeout = ACCEPT_POLL

    def __init__(self, address, handler, state: dict, store: Store, out_dir: Path):
        super().__init__(address, handler)
        self.state = state
        self.store = store
        self.out_dir = out_dir
        self.pending_shutdown = False
        self.result: dict | None = None
        self.select_lock = threading.Lock()
        self._in_flight = 0
        self._in_flight_lock = threading.Lock()
        self._idle = threading.Event()
        self._idle.set()

    def begin_request(self) -> None:
        with self._in_flight_lock:
            self._in_flight += 1
            self._idle.clear()

    def end_request(self) -> None:
        with self._in_flight_lock:
            self._in_flight -= 1
            if self._in_flight <= 0:
                self._idle.set()

    def drain(self, timeout: float = 1.0) -> bool:
        """Wait until no request is being served, or give up after ``timeout``.

        server_close() does not join workers -- daemon threads are what let the
        process exit while an idle preconnect is still parked. That also means
        the store can be closed while a handler is mid-query, which turns a
        cancelled page load into ProgrammingError on stderr. Only parsed
        requests are counted, so a parked preconnect never delays the exit.

        ``timeout`` is an upper bound on the wait, not a promise: a handler that
        takes longer is simply cut off when the process exits. Local queries
        finish in microseconds, so the distinction only matters for a client
        that reads its response very slowly.
        """
        return self._idle.wait(timeout)

    def handle_error(self, request, client_address) -> None:
        """Connection resets are routine; anything else keeps its traceback.

        ThreadingMixIn routes every worker exception here. Navigating away from
        the page cancels the in-flight request and raises ConnectionResetError,
        so the default traceback would fill stderr during normal use while still
        hiding a genuine bug behind the same noise.
        """
        exc = sys.exc_info()[1]
        if not VERBOSE and isinstance(exc, (ConnectionError, TimeoutError)):
            return
        super().handle_error(request, client_address)


class Handler(BaseHTTPRequestHandler):
    server_version = "PalettePicker/0.2"
    timeout = CLIENT_READ_TIMEOUT

    def parse_request(self) -> bool:
        parsed = super().parse_request()
        if parsed:
            # Only a real request counts as in flight. A preconnect blocks below
            # this in readline() and must not make drain() wait for it.
            self._in_request = True
            self.server.begin_request()  # type: ignore
        return parsed

    def handle_one_request(self) -> None:
        try:
            super().handle_one_request()
        finally:
            if getattr(self, "_in_request", False):
                self._in_request = False
                self.server.end_request()  # type: ignore

    def log_message(self, fmt, *args):
        if VERBOSE:
            super().log_message(fmt, *args)

    def _json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _html(self, body: bytes) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _static(self, name: str, mime: str) -> None:
        path = WEB / name
        if not path.exists():
            self._json({"error": f"missing {name}"}, 404)
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        server: PickerServer = self.server  # type: ignore
        if path == "/":
            page = WEB / "index.html"
            if not page.exists():
                self._json({"error": "web/index.html missing"}, 500)
                return
            html = page.read_text(encoding="utf-8").replace(
                "/*__STATE__*/",
                json.dumps(server.state, ensure_ascii=False).replace("<", "\\u003c"))
            self._html(html.encode("utf-8"))
        elif path == "/style.css":
            self._static("style.css", "text/css; charset=utf-8")
        elif path in ("/app.js", "/preview.js"):
            self._static(path.lstrip("/"), "application/javascript; charset=utf-8")
        elif path == "/api/state":
            self._json(server.state)
        elif path == "/api/history":
            self._json({"schemes": server.store.list_schemes()})
        elif path.startswith("/api/history/"):
            raw_id = path[len("/api/history/"):]
            if not raw_id.isdigit():
                self._json({"error": "invalid scheme id"}, 400)
                return
            scheme = server.store.get_scheme(int(raw_id))
            if scheme is None:
                self._json({"error": "not found"}, 404)
                return
            self._json({"scheme": scheme})
        elif path == "/api/health":
            self._json({"ok": True})
        else:
            self._json({"error": "not found"}, 404)

    def _read_json(self) -> tuple[dict | None, int | None]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return None, 400
        if length <= 0 or length > MAX_BODY:
            return None, 413
        try:
            body = json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return None, 400
        return (body if isinstance(body, dict) else None), (None if isinstance(body, dict) else 400)

    def _fields(self, server: "PickerServer"):
        body, error = self._read_json()
        if error:
            self._json({"error": "invalid request body"}, error)
            return None, None
        palette_by_id = {p["id"]: p for p in server.state["palettes"]}
        palette = palette_by_id.get(str(body.get("paletteId", "")))
        if palette is None:
            self._json({"error": "unknown paletteId"}, 400)
            return None, None
        try:
            fields = normalize_body(body, palette, server.state["args"])
        except (BadRequest, ValueError) as exc:
            self._json({"error": str(exc)}, 400)
            return None, None
        # Both endpoints must resolve the referenced palettes: preview would
        # otherwise silently ignore a bad source and still return 200.
        if any(src not in palette_by_id for src in fields["slotSources"].values()):
            self._json({"error": "slotSources references an unknown palette"}, 400)
            return None, None
        return palette, fields

    def do_POST(self) -> None:
        server: PickerServer = self.server  # type: ignore
        endpoint = urlparse(self.path).path
        if endpoint == "/api/forge":
            self._forge(server)
        elif endpoint == "/api/preview":
            self._preview(server)
        elif endpoint == "/api/select":
            self._select(server)
        elif endpoint == "/api/shutdown":
            self._json({"ok": True})
            server.pending_shutdown = True
        else:
            self._json({"error": "not found"}, 404)

    def _forge(self, _server: "PickerServer") -> None:
        body, error = self._read_json()
        if error:
            self._json({"error": "invalid request body"}, error)
            return
        try:
            primary = _validate_hex_opt(body.get("primary"), "primary")
            accent = _validate_hex_opt(body.get("accent"), "accent")
            brand_policy = body.get("brandPolicy") or pf.DEFAULT_BRAND_POLICY
            if brand_policy not in pf.BRAND_POLICIES:
                raise BadRequest(f"invalid brandPolicy: {brand_policy!r}")
            tweaks = _validate_tweaks(body.get("tweaks"))
            count = body.get("count", 8)
            if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= len(pf.RECIPES):
                raise BadRequest(f"count must be an integer in 1..{len(pf.RECIPES)}")
            standard = px.normalize_standard(body.get("standard"))
        except (BadRequest, ValueError) as exc:
            self._json({"error": str(exc)}, 400)
            return
        payload = forge_candidates_payload(
            primary, accent, brand_policy=brand_policy, tweaks=tweaks, count=count)
        for cand in payload["candidates"]:
            cand["gate"] = px.evaluate_gate({"tokens": cand["tokens"]}, standard)
        self._json(payload)

    def _preview(self, server: "PickerServer") -> None:
        body, error = self._read_json()
        if error:
            self._json({"error": "invalid request body"}, error)
            return
        palette_id = str(body.get("paletteId", ""))
        if palette_id.startswith("forge-"):
            try:
                selection, fields = make_forge_selection(
                    body, server.state["args"], server.state["palettes"])
            except (BadRequest, ValueError) as exc:
                self._json({"error": str(exc)}, 400)
                return
            gate = px.evaluate_gate({"tokens": selection["tokens"]}, fields["standard"])
            self._json({"roles": selection["tokens"], "contrast": selection["contrast"],
                        "status": selection["status"], "statusOn": selection["statusOn"],
                        "deltaE": selection["deltaE"], "deltaEMethod": "oklab-euclidean",
                        "gamutClamped": selection["gamutClamped"],
                        "gate": {"ok": gate["ok"], "standard": gate["standard"],
                                 "failures": gate["failures"]}})
            return

        palette_by_id = {p["id"]: p for p in server.state["palettes"]}
        palette = palette_by_id.get(palette_id)
        if palette is None:
            self._json({"error": "unknown paletteId"}, 400)
            return
        try:
            fields = normalize_body(body, palette, server.state["args"])
        except (BadRequest, ValueError) as exc:
            self._json({"error": str(exc)}, 400)
            return
        if any(src not in palette_by_id for src in fields["slotSources"].values()):
            self._json({"error": "slotSources references an unknown palette"}, 400)
            return
        try:
            tokens, contrast, delta_e, clamped = resolve(
                palette, fields["mode"], fields["tweaks"], fields["brandHex"])
        except ValueError as exc:
            self._json({"error": str(exc)}, 400)
            return
        if fields["slotSources"]:
            lookup = {p["id"]: p for p in server.state["palettes"]}
            tokens = apply_slot_sources(tokens, fields["slotSources"], lookup)
            contrast = {m: ep.measured_contrast({"roles": r})
                        for m, r in tokens.items()}
        gate = px.evaluate_gate({"tokens": tokens}, fields["standard"])
        self._json({"roles": tokens, "contrast": contrast,
                    "deltaE": delta_e, "deltaEMethod": "oklab-euclidean",
                    "gamutClamped": clamped,
                    "gate": {"ok": gate["ok"], "standard": gate["standard"],
                             "failures": gate["failures"]}})

    def _select(self, server: "PickerServer") -> None:
        """Write the five exports, one selection at a time.

        Threads made two selections genuinely concurrent, and both would run
        write_exports() over the same directory: a client could end up with
        selection.json from one palette and tokens.css from another. Only the
        write is serialised -- reading the body and deriving the tokens are pure
        work, and holding the lock across a slow upload would fail an innocent
        click with "another selection is being written" while nothing is being
        written.
        """
        if server.pending_shutdown:
            self._json({"error": "picker is shutting down"}, 503)
            return
        body, error = self._read_json()
        if error:
            self._json({"error": "invalid request body"}, error)
            return
        palette_id = str(body.get("paletteId", ""))
        if palette_id.startswith("forge-"):
            try:
                selection, fields = make_forge_selection(
                    body, server.state["args"], server.state["palettes"])
            except (BadRequest, ValueError) as exc:
                self._json({"error": str(exc)}, 400)
                return
        else:
            palette_by_id = {p["id"]: p for p in server.state["palettes"]}
            palette = palette_by_id.get(palette_id)
            if palette is None:
                self._json({"error": "unknown paletteId"}, 400)
                return
            try:
                fields = normalize_body(body, palette, server.state["args"])
            except (BadRequest, ValueError) as exc:
                self._json({"error": str(exc)}, 400)
                return
            if any(src not in palette_by_id for src in fields["slotSources"].values()):
                self._json({"error": "slotSources references an unknown palette"}, 400)
                return
            selection = make_selection(
                palette, fields["mode"], fields["name"], server.state["args"]["use"],
                fields["brandHex"], fields["tweaks"], fields["locks"],
                fields["slotSources"], server.state["palettes"])
        gate = px.evaluate_gate(selection, fields["standard"])
        if not gate["ok"] and not fields["override"]:
            self._json({"error": "contrast gate failed", "gate": gate}, 409)
            return
        # Recorded before the write: selection.json, the tokens.css header and
        # the SQLite payload all carry the contract this selection was judged
        # against, so a relaxed (AA) export is never indistinguishable from AAA.
        selection["gateStandard"] = fields["standard"]
        selection["gateOverride"] = fields["override"]
        selection["gate"] = gate
        contrast = {
            m: {"fgOnBg": v["fgOnBg"], "override": fields["override"],
                "standard": fields["standard"]}
            for m, v in selection["contrast"].items()
        }

        if not server.select_lock.acquire(blocking=False):
            self._json({"error": "another selection is being written"}, 503)
            return
        try:
            # Checked inside the lock: another select may have finished between
            # the check above and this acquire, and it must stay the only one.
            if server.pending_shutdown:
                self._json({"error": "picker is shutting down"}, 503)
                return
            try:
                outputs = px.write_exports(server.out_dir, selection, gate)
                path = server.out_dir / "selection.json"
                scheme_id = server.store.save(
                    name=selection["name"], palette_id=selection["palette"]["id"],
                    mode=fields["mode"],
                    tweaks=selection["tweaks"], brand_hex=selection["brand"]["hex"]
                    if selection["brand"] else None,
                    payload=selection, out_dir=str(server.out_dir),
                    contrast=contrast, override=fields["override"])
            except (OSError, ValueError) as exc:
                self._json({"error": str(exc)}, 500)
                return

            server.result = {"selection": str(path), "schemeId": scheme_id,
                             "outputs": outputs, "gate": gate}
            self._json(server.result)
            server.pending_shutdown = True   # after this response is flushed
        finally:
            server.select_lock.release()


def headless(args: argparse.Namespace, palettes: list[dict], store: Store) -> dict:
    if not args.palette:
        raise SystemExit("--no-ui requires --palette <slug>")
    palette = next((p for p in palettes if p["slug"] == args.palette), None)
    if palette is None:
        raise SystemExit(f"unknown palette: {args.palette}")
    mode = args.mode if args.mode != "auto" else palette["preferredMode"]
    selection = make_selection(palette, mode, args.name, args.use,
                               args.brand, palettes=palettes)
    standard = px.normalize_standard(getattr(args, "contrast_standard", "AAA"))
    gate = px.evaluate_gate(selection, standard)
    override = bool(getattr(args, "allow_weak_contrast", False))
    if not gate["ok"] and not override:
        details = "; ".join(f["detail"] for f in gate["failures"])
        raise SystemExit(
            f"contrast gate failed ({standard}): {details}\n"
            f"Lower the contract with --contrast-standard AA, or pass "
            f"--allow-weak-contrast to override explicitly.")
    selection["gateStandard"] = standard
    selection["gateOverride"] = override
    selection["gate"] = gate
    outputs = px.write_exports(Path(args.out), selection, gate)
    path = Path(args.out) / "selection.json"
    contrast = {m: {"fgOnBg": v["fgOnBg"], "override": override, "standard": standard}
                for m, v in selection["contrast"].items()}
    scheme_id = store.save(
        name=selection["name"], palette_id=palette["id"], mode=mode,
        tweaks={}, brand_hex=args.brand, payload=selection,
        out_dir=str(Path(args.out).resolve()), contrast=contrast, override=override)
    return {"selection": str(path), "schemeId": scheme_id,
            "outputs": outputs, "gate": gate}


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="交互式配色选择器（零外部依赖）")
    ap.add_argument("--for", dest="use", default="dashboard",
                    choices=["landing", "dashboard", "docs", "mobile"],
                    help="用途，影响预览模板与筛选")
    ap.add_argument("--mode", default="auto", choices=["auto", "pair", "light", "dark"],
                    help="auto 用卡片 preferredMode；pair 同时出亮暗")
    ap.add_argument("--brand", help="品牌色 HEX，如 #0055FF")
    ap.add_argument("--primary", help="双色生成主色 HEX，如 #25CDBD（自动切到双色生成页签）")
    ap.add_argument("--accent", help="双色生成强调色 HEX，如 #FF6600")
    ap.add_argument("--brand-policy", dest="brand_policy",
                    default=pf.DEFAULT_BRAND_POLICY, choices=list(pf.BRAND_POLICIES),
                    help="双色生成策略：adaptive（默认）或 strict")
    ap.add_argument("--palette", help="配色 slug；--no-ui 时必填")
    ap.add_argument("--name", default="untitled", help="方案名")
    ap.add_argument("--out", default="./color-tokens", help="产物目录")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--no-ui", action="store_true", help="不启服务，直接出 5 格式产物")
    ap.add_argument("--allow-weak-contrast", action="store_true",
                    help="显式覆盖对比度门禁（记入 DB override）")
    ap.add_argument("--contrast-standard", dest="contrast_standard",
                    default="AAA", choices=list(px.STANDARDS),
                    help="对比度契约：AAA(默认，正文 7:1) 或 AA(正文 4.5:1)")
    ap.add_argument("--verbose", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    global VERBOSE
    args = build_parser().parse_args(argv)
    VERBOSE = args.verbose
    if args.brand and not args.brand.startswith("#"):
        raise SystemExit("--brand must be a HEX colour like #0055FF")
    if args.primary and not re.fullmatch(r"#[0-9a-fA-F]{6}", args.primary):
        raise SystemExit("--primary must be a HEX colour like #25CDBD")
    if args.accent and not re.fullmatch(r"#[0-9a-fA-F]{6}", args.accent):
        raise SystemExit("--accent must be a HEX colour like #FF6600")
    palettes = load_palettes()
    store = Store(args.db)
    # Skipping the close is safe -- SQLite has already committed and the process
    # is about to exit -- while closing under a live handler is not.
    drained = True
    try:
        if args.no_ui:
            result = headless(args, palettes, store)
            print(json.dumps(result, ensure_ascii=False))
            return 0

        port = find_port(args.port)
        state = {
            "palettes": palettes,
            "args": {"use": args.use, "mode": args.mode, "name": args.name,
                     "brand": args.brand, "out": args.out,
                     "primary": args.primary.upper() if args.primary else None,
                     "accent": args.accent.upper() if args.accent else None,
                     "brandPolicy": args.brand_policy},
            "history": store.list_schemes(),
        }
        server = PickerServer(("127.0.0.1", port), Handler, state, store, Path(args.out))
        url = f"http://127.0.0.1:{port}/"
        print(f"picker ready: {url}", flush=True)
        try:
            px.open_browser(url)
        except Exception:
            print(f"browser unavailable, open manually: {url}", flush=True)

        # pending_shutdown is set by the worker serving /api/select, so the
        # accept below must return periodically (PickerServer.timeout) for the
        # loop to notice it.
        deadline = time.time() + 30 * 60
        while not server.pending_shutdown and time.time() < deadline:
            server.handle_request()
        server.server_close()
        # Workers outlive the listening socket; let them finish before the store
        # is closed underneath them.
        drained = server.drain()

        if not server.result:
            print("no selection received", file=sys.stderr)
            return 1
        print(json.dumps(server.result, ensure_ascii=False))
        return 0
    finally:
        if drained:
            store.close()


if __name__ == "__main__":
    sys.exit(main())
