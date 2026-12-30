"""Write bringup/probe.html: the stage 0 tracker, built from data/probe_points.json.

The page is one self-contained file (no network). Readings are kept in the browser per board
(localStorage) and exported as <board>_probe.json, which `shieldtest import-probe` reads. The pass rules
in the page mirror stages/s0_probe.py (tests/test_probepage.py keeps them in step).
"""

import json

from .runner import load_json
from .stages.s0_probe import LT1_OHM, NOT_SHORT_OHM, OPEN_OHM

TEMPLATE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Shield probe tracker (stage 0)</title>
<style>
:root{--ok:#1f8a4c;--bad:#c62828;--mute:#6b6b73;--line:#dcdce2;--bg:#fafafc}
*{box-sizing:border-box}body{font:14px -apple-system,Segoe UI,Roboto,sans-serif;margin:0;color:#1d1d1f;background:var(--bg)}
header{position:sticky;top:0;background:#fff;border-bottom:1px solid var(--line);padding:10px 16px;display:flex;gap:12px;align-items:center;flex-wrap:wrap;z-index:2}
h1{font-size:17px;margin:0 12px 0 0}select,button,input{font:inherit}
button{border:1px solid var(--line);background:#fff;border-radius:6px;padding:5px 10px;cursor:pointer}
button.primary{background:#1d1d1f;color:#fff;border-color:#1d1d1f}
.summary{margin-left:auto;font-weight:600}.summary .bad{color:var(--bad)}.summary .ok{color:var(--ok)}
main{padding:8px 16px 40px;max-width:1100px}
h2{font-size:15px;margin:22px 0 6px}p.note{color:var(--mute);margin:4px 0 10px}
table{border-collapse:collapse;width:100%;background:#fff}
th,td{border-bottom:1px solid var(--line);padding:5px 8px;text-align:left;vertical-align:middle}
th{font-size:12px;color:var(--mute);font-weight:600}
td.id{font-weight:600;width:52px}td.exp{color:var(--mute);width:150px}
td input{width:110px;padding:4px 6px;border:1px solid var(--line);border-radius:5px}
td.st{width:60px;font-weight:600}td.st.ok{color:var(--ok)}td.st.bad{color:var(--bad)}
tr.bad td.id{color:var(--bad)}td.catch{color:var(--mute);font-size:12px}
</style></head><body>
<header>
 <h1>Probe tracker</h1>
 <label>Board <input id="board" size="7" placeholder="0037" autocomplete="off"></label>
 <label>Operator <input id="op" size="10"></label>
 <button class="primary" id="export">Export JSON</button>
 <button id="import">Import</button><input type="file" id="file" accept=".json" hidden>
 <button id="clear">Clear board</button>
 <span class="summary" id="sum"></span>
</header>
<main>
<p class="note"><b>Before first power</b>, supply off and nothing plugged in:<br>
1. Look over the J1 joints (Pi header) for bridges.<br>
2. Meter in ohms (not beep), red on TP22, black on TP23 (both on the underside): the reading must
climb past 10 kΩ. The same with red on TP7, black on TP13 (J9 + and −). If either stays low, stop: do not power the board.
(Low with the leads swapped is normal: that is diode D2.)<br>
3. Check the cable with no board on it: supply at 24 V, limit 100 mA, find + and − at its loose end (don't let the
probes touch), supply off. Seen with the parts side up
and the opening of J9 toward you, − is on the left (pins 1-2) and + on the right (pins 3-4), as marked on the board.<br>
If the supply sits at its current limit when the board is on, switch it off: about 0.4 V points to a reversed
cable, near 0 V to a short.</p>
<p class="note">Type each reading as a
plain number in the unit its row shows (volts, mA, seconds). Readings save in this browser per board. Export
gives <code>0037_probe.json</code> for <code>shieldtest import-probe</code>. Meter black lead on TP23 (GND).</p>
<div id="sections"></div>
</main>
<script>
const DATA = __DATA__;
const NOT_SHORT = __NOT_SHORT__, LT1 = __LT1__, OPEN = __OPEN__;
const BOARD_OK = /^(\d{4}|NS-\d{2}|NS-REF)$/;   // same rule as shieldtest's BOARD_RE
const $ = id => document.getElementById(id);

function parseNum(s){
  let t = String(s).trim().replace(/[Ωω]/g,"");
  let low = t.toLowerCase();
  for (const w of ["ohms","ohm"]) if (low.endsWith(w)) { t=t.slice(0,-w.length).trim(); low=low.slice(0,-w.length).trim(); }
  if (["ol","o.l","o.l.","open","inf"].includes(low)) return Infinity;
  if (/(mv|ma|ms)$/.test(low)) return NaN;
  if (low && "vas%".includes(low.slice(-1))) { t=t.slice(0,-1).trim(); low=low.slice(0,-1).trim(); }
  let mult = 1;
  if (low.endsWith("meg")) { t=t.slice(0,-3); mult=1e6; }
  else if (low.endsWith("k")) { t=t.slice(0,-1); mult=1e3; }
  else if (t.endsWith("M")) { t=t.slice(0,-1); mult=1e6; }
  else if (t.endsWith("m")) return NaN;
  const v = Number(t.trim());
  return t.trim()==="" ? NaN : v*mult;
}
function evaluate(p, raw){
  if (raw===undefined || String(raw).trim()==="") return null;
  if (p.kind==="visual") return ["ok","pass","yes","y","good"].includes(String(raw).trim().toLowerCase());
  const v = parseNum(raw); if (Number.isNaN(v)) return false;
  if (p.kind==="not_short") return v > NOT_SHORT;
  if (p.kind==="lt1") return v < LT1;
  if (p.kind==="open") return v > OPEN;
  if (p.kind==="range") return v >= p.min && v <= p.max;
  if (p.kind==="record") return true;
  return false;
}
function expectText(p){
  const u = p.unit || "";
  return {not_short:"not short (> "+NOT_SHORT+" Ω)", lt1:"< "+LT1+" Ω", open:"open (OL)", visual:"ok",
          record:"record ("+u+")", range: p.min+" – "+p.max+" "+u}[p.kind];
}
function key(){ return "shieldprobe:"+$("board").value; }
function load(){ try { return JSON.parse(localStorage.getItem(key())||"{}"); } catch(e){ return {}; } }
function save(d){ localStorage.setItem(key(), JSON.stringify(d)); }

function render(){
  const d = load(); $("op").value = d._operator||"";
  const host = $("sections"); host.innerHTML = "";
  const known = BOARD_OK.test($("board").value);
  for (const b of ["export","clear","op"]) $(b).disabled = !known;
  if (!known){ host.textContent = "Type the four digits on the board's label at the top, then Enter."; $("sum").textContent = ""; return; }
  for (const s of DATA.sections){
    const h = document.createElement("h2"); h.textContent = s.id+". "+s.title; host.appendChild(h);
    const t = document.createElement("table");
    t.innerHTML = "<tr><th>#</th><th>From</th><th>To</th><th>Expect</th><th>Reading</th><th></th><th>Catches</th></tr>";
    for (const p of DATA.points.filter(p=>p.s===s.id)){
      const tr = document.createElement("tr"); tr.dataset.id = p.id;
      tr.innerHTML = `<td class="id">${p.id}</td><td>${p.from}</td><td>${p.to}</td><td class="exp">${expectText(p)}</td>
        <td><input data-id="${p.id}"></td><td class="st"></td><td class="catch">${p.catches||""}</td>`;
      const inp = tr.querySelector("input"); inp.value = d[p.id] ?? "";
      inp.addEventListener("input", ()=>{ const dd = load(); dd[p.id]=inp.value; save(dd); mark(tr,p,inp.value); summary(); });
      mark(tr,p,inp.value); t.appendChild(tr);
    }
    host.appendChild(t);
  }
  summary();
}
function mark(tr,p,v){
  const r = evaluate(p,v), st = tr.querySelector(".st");
  st.className = "st "+(r===null?"":r?"ok":"bad"); st.textContent = r===null?"":r?"ok":"FAIL";
  tr.classList.toggle("bad", r===false);
}
function summary(){
  const d = load(); let done=0, bad=0;
  for (const p of DATA.points){ const r = evaluate(p,d[p.id]); if (r!==null) done++; if (r===false) bad++; }
  $("sum").innerHTML = `${done}/${DATA.points.length} read · `+(bad?`<span class="bad">${bad} fail</span>`:`<span class="ok">0 fail</span>`);
}
$("board").value = localStorage.getItem("shieldprobe:last") || "";
$("board").addEventListener("change", ()=>{ $("board").value = $("board").value.trim().toUpperCase(); if (BOARD_OK.test($("board").value)) localStorage.setItem("shieldprobe:last",$("board").value); render(); });
$("op").addEventListener("input", ()=>{ const d=load(); d._operator=$("op").value; save(d); });
$("export").addEventListener("click", ()=>{
  const d = load(), values = {};
  for (const p of DATA.points) if (d[p.id]!==undefined && String(d[p.id]).trim()!=="") values[p.id]=d[p.id];
  const out = {board:$("board").value, operator:d._operator||"", exported_at:new Date().toISOString(), values};
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([JSON.stringify(out,null,1)],{type:"application/json"}));
  a.download = $("board").value+"_probe.json"; a.click();
});
$("import").addEventListener("click", ()=>$("file").click());
$("file").addEventListener("change", ev=>{
  const f = ev.target.files[0]; if (!f) return;
  f.text().then(txt=>{ const j = JSON.parse(txt); if (j.board) { $("board").value=j.board; localStorage.setItem("shieldprobe:last",j.board); }
    const d = load(); Object.assign(d, j.values||{}); if (j.operator) d._operator=j.operator; save(d); render(); });
});
$("clear").addEventListener("click", ()=>{ if (confirm("Clear all readings for "+$("board").value+"?")) { localStorage.removeItem(key()); render(); } });
render();
</script></body></html>
"""


def build():
    data = load_json("probe_points.json")
    data = {"sections": data["sections"], "points": data["points"]}
    return (TEMPLATE.replace("__DATA__", json.dumps(data, separators=(",", ":")))
            .replace("__NOT_SHORT__", "%g" % NOT_SHORT_OHM).replace("__LT1__", "%g" % LT1_OHM)
            .replace("__OPEN__", "%g" % OPEN_OHM))


def write(path):
    with open(path, "w") as f:
        f.write(build())
