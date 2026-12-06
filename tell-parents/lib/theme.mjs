export function baseCSS() {
  return `
:root{
  --paper:#f3efe6; --card:#fffdf7; --ink:#1a1d23; --ink2:#5b6472; --ink3:#8d95a3;
  --line:#e0d9cb; --line2:#cfc6b4; --accent:#1d4ed8; --accent-soft:#e8edff;
  --ok:#0f7a4a; --warn:#a8620a; --bad:#b5342a;
  --shadow:0 1px 2px rgba(26,29,35,.06),0 12px 32px rgba(26,29,35,.08);
  --r:14px;
  --sans:"PingFang SC","Microsoft YaHei","Noto Sans CJK SC","Source Han Sans SC",system-ui,-apple-system,sans-serif;
  --mono:"SFMono-Regular","Cascadia Mono","JetBrains Mono",Consolas,"Liberation Mono",monospace;
}
*{box-sizing:border-box}
html,body{margin:0;padding:0}
body{
  background:var(--paper); color:var(--ink); font-family:var(--sans);
  -webkit-font-smoothing:antialiased; line-height:1.6;
  background-image:radial-gradient(rgba(26,29,35,.035) 1px,transparent 1px);
  background-size:22px 22px;
}
.wrap{max-width:1180px;margin:0 auto;padding:28px 28px 72px}
.top{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;flex-wrap:wrap;margin-bottom:18px}
.eyebrow{font-family:var(--mono);font-size:13px;letter-spacing:.14em;text-transform:uppercase;color:var(--ink3);margin-bottom:4px}
h1{font-size:32px;line-height:1.2;margin:0;letter-spacing:-.01em}
.meta{display:flex;gap:8px;align-items:center;flex-wrap:wrap;min-width:0;max-width:100%}
.chip{display:inline-flex;align-items:center;gap:6px;border:1px solid var(--line);background:var(--card);border-radius:999px;padding:4px 10px;font-size:13px;color:var(--ink2);font-family:var(--mono)}
.chip--ver{background:var(--ink);border-color:var(--ink);color:#fff}
.conclusion{
  background:var(--card);border:1px solid var(--line);border-left:4px solid var(--accent);
  border-radius:var(--r);padding:18px 22px;margin:14px 0 20px;box-shadow:var(--shadow);
  font-size:25px;line-height:1.5;font-weight:600;letter-spacing:.01em;
}
.conclusion small{display:block;font-weight:400;font-size:14px;color:var(--ink3);font-family:var(--mono);margin-top:6px;letter-spacing:.04em}
.layout{display:grid;grid-template-columns:minmax(0,1.55fr) minmax(300px,.85fr);gap:18px;align-items:start}
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--r);box-shadow:var(--shadow)}
.stage{position:relative;overflow:hidden;background:
  linear-gradient(180deg,rgba(29,78,216,.045),rgba(255,253,247,0) 42%),
  repeating-linear-gradient(90deg,rgba(26,29,35,.035) 0 1px,transparent 1px 40px),
  repeating-linear-gradient(0deg,rgba(26,29,35,.035) 0 1px,transparent 1px 40px);
  min-height:420px}
.stage svg{display:block;width:100%;height:auto}
.stage canvas{position:absolute;inset:0;width:100%;height:100%;display:none}
.stage.live canvas{display:block}
.stage.live svg{visibility:hidden}
.hint{position:absolute;left:14px;bottom:12px;font-family:var(--mono);font-size:12px;color:var(--ink3);background:rgba(255,253,247,.86);border:1px solid var(--line);border-radius:999px;padding:3px 9px;pointer-events:none}
.anchors{position:absolute;inset:0;pointer-events:none}
.anchors b{position:absolute;transform:translate(-50%,-50%);width:30px;height:30px;border-radius:50%;background:#16181d;color:#fff;border:2px solid #fff;display:flex;align-items:center;justify-content:center;font-size:15px;font-weight:700;box-shadow:0 2px 6px rgba(0,0,0,.25)}
.legend{padding:16px 18px}
.legend h2,.side h2{font-size:14px;font-family:var(--mono);letter-spacing:.12em;text-transform:uppercase;color:var(--ink3);margin:0 0 10px}
.legend ol{list-style:none;margin:0;padding:0;display:grid;gap:10px}
.legend li{display:grid;grid-template-columns:30px 1fr;gap:10px;align-items:start;cursor:pointer}
.legend .num{width:28px;height:28px;border-radius:50%;background:var(--ink);color:#fff;font-size:15px;font-weight:700;display:flex;align-items:center;justify-content:center}
.legend .t{font-size:17px;font-weight:600}
.legend .s{display:block;font-size:14px;color:var(--ink3);font-family:var(--mono);margin-top:2px}
.legend li:hover .num,.legend li.on .num{background:var(--accent)}
.side{padding:18px;display:grid;gap:18px}
.stats{display:grid;gap:10px}
.stat{border-top:1px solid var(--line);padding-top:10px;display:flex;align-items:baseline;justify-content:space-between;gap:10px}
.stat:first-child{border-top:0;padding-top:0}
.stat .v{font-size:36px;font-weight:700;letter-spacing:-.02em;font-variant-numeric:tabular-nums;line-height:1}
.stat .v small{font-size:15px;font-weight:600;color:var(--ink2);margin-left:3px}
.stat .k{font-size:15px;color:var(--ink2);text-align:right}
.stat .n{display:block;font-size:12px;color:var(--ink3);font-family:var(--mono)}
.checks{display:grid;gap:8px}
.check{display:flex;gap:10px;align-items:flex-start;border:1px solid var(--line);border-radius:10px;padding:9px 11px;background:#fff}
.check .dot{width:10px;height:10px;border-radius:50%;margin-top:6px;flex:0 0 auto}
.check.pass .dot{background:var(--ok)} .check.warn .dot{background:var(--warn)} .check.bad .dot{background:var(--bad)}
.check .h{font-size:15px;font-weight:700;margin-right:6px}
.check .x{font-size:14px;color:var(--ink2)}
.basis{background:var(--card);border:1px dashed var(--line2);border-radius:var(--r);padding:14px 18px;margin-top:18px;font-size:14px;color:var(--ink2);line-height:1.7}
.basis b{font-family:var(--mono);font-size:12px;letter-spacing:.1em;color:var(--ink3);display:block;margin-bottom:4px;text-transform:uppercase}
.cta{display:flex;gap:10px;margin-top:18px;flex-wrap:wrap}
.btn{appearance:none;border:1px solid var(--ink);background:var(--ink);color:#fff;border-radius:12px;padding:13px 22px;font-size:17px;font-weight:600;cursor:pointer;font-family:var(--sans);display:inline-flex;align-items:center;gap:8px}
.btn:hover{background:#000}
.btn.ghost{background:var(--card);color:var(--ink);border-color:var(--line2)}
.foot{margin-top:22px;display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;font-size:12.5px;color:var(--ink3);font-family:var(--mono)}
table{width:100%;border-collapse:collapse;font-size:15px}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line)}
th{font-family:var(--mono);font-size:12px;letter-spacing:.08em;color:var(--ink3);font-weight:400;text-transform:none}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
.tag{display:inline-block;border-radius:6px;padding:1px 7px;font-size:12px;font-family:var(--mono);border:1px solid var(--line2);color:var(--ink2)}
@media (max-width:900px){
  .wrap{padding:18px 16px 56px}
  .layout{grid-template-columns:1fr}
  h1{font-size:26px}
  .conclusion{font-size:22px}
  .stage{min-height:300px}
}
@media print{
  body{background:#fff;background-image:none}
  .wrap{max-width:none;padding:0}
  .cta,.hint{display:none!important}
  .card,.conclusion{box-shadow:none}
  .stage canvas{display:none!important}
  .stage svg{visibility:visible!important}
  .anchors{display:none}
}
`;
}
