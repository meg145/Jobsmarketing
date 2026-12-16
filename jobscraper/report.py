"""Write CSV exports and a self-contained, filterable HTML dashboard."""
from __future__ import annotations

import csv
import re
import json
from datetime import datetime
from pathlib import Path

from .classify import all_categories, institution_type
from .location import STATES

COLUMNS = ["first_seen", "posted_at", "title", "company", "institution", "location", "categories",
           "remote", "salary", "source", "url"]


_ABBR = re.compile(r"(?:,\s*|^|\s)(" + "|".join(STATES) + r")\b")
_NAME = {name.lower(): abbr for abbr, name in STATES.items()}


def _state(location: str) -> str:
    """Best-effort two-letter state for the dashboard's state filter."""
    loc = location or ""
    m = _ABBR.search(loc)
    if m:
        return m.group(1)
    low = loc.lower()
    for name, abbr in _NAME.items():
        if name in low:
            return abbr
    return "Remote/US" if "remote" in low else ""


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({**r, "remote": "yes" if r.get("remote") else ""})


def write_html(out_dir: Path, rows: list[dict], today: str, overrides: dict | None = None) -> None:
    """Write jobs.json (one record per line) and index.html. The page embeds the data
    when it is small (so it also opens straight from disk) and fetches jobs.json otherwise."""
    data = [{
        "t": r["title"], "c": r["company"], "l": r["location"], "s": _state(r["location"]),
        "cat": [c for c in (r["categories"] or "").split(",") if c], "u": r["url"],
        "src": r["source"], "f": r["first_seen"], "p": r["posted_at"] or "",
        "r": bool(r["remote"]), "$": r["salary"] or "", "i": institution_type(r["company"], overrides),
    } for r in rows]
    body = "[\n" + ",\n".join(json.dumps(d, ensure_ascii=False) for d in data) + "\n]\n"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "jobs.json").write_text(body, encoding="utf-8")
    inline = ""
    if len(body) < 100_000:
        inline = '<script id="inline" type="application/json">' + body.replace("</", "<\\/") + "</script>"
    page = TEMPLATE.replace("__INLINE__", inline) \
                   .replace("__CATS__", json.dumps(all_categories())) \
                   .replace("__TODAY__", today) \
                   .replace("__UPDATED__", datetime.now().strftime("%b %-d, %Y"))
    (out_dir / "index.html").write_text(page, encoding="utf-8")


def write_all(out_dir: Path, rows: list[dict], today: str, overrides: dict | None = None) -> None:
    for r in rows:
        r["institution"] = institution_type(r["company"], overrides)
    write_csv(out_dir / "jobs_active.csv", rows)
    write_csv(out_dir / "daily" / f"new_{today}.csv", [r for r in rows if r["first_seen"] == today])
    write_html(out_dir, rows, today, overrides)


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>US lending jobs</title>
<meta name="claude:search" content="A daily-updated board of US lending operations jobs: mortgage, consumer, private and asset-based lending, underwriting and credit roles at banks, credit unions and lenders. Search and filter by category, state, employer type, source, remote and new today; each job links to its posting. Styled like a central bank bulletin with bar charts above a searchable job table.">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Libre+Caslon+Text&family=Inter:wght@400;500;600&display=swap" rel="stylesheet">
<style>
:root{color-scheme:light dark;--bg:light-dark(#fff,#0d1416);--ink:light-dark(#14161a,#e6eceb);--mute:light-dark(#5d636b,#97a3a4);--rule:light-dark(#dfe2e5,#25312f);--acc:light-dark(#0b5d63,#5cc2c8);--soft:light-dark(#e7f1f1,#132326)}
:root[data-theme=light]{color-scheme:light}:root[data-theme=dark]{color-scheme:dark}
*{box-sizing:border-box;min-width:0}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 Inter,system-ui,sans-serif;overflow-x:clip}
.wrap{max-width:1240px;margin:0 auto;padding:0 20px}
header{border-bottom:2px solid var(--ink);padding:28px 0 18px}
h1{font:400 clamp(32px,5vw,50px)/1.05 "Libre Caslon Text",Georgia,serif;margin:0 0 10px}
.sub{color:var(--mute);margin:0}
.top{display:grid;grid-template-columns:minmax(0,2fr) minmax(0,1fr);gap:36px;padding:24px 0;border-bottom:1px solid var(--rule)}
@media(max-width:820px){.top{grid-template-columns:minmax(0,1fr)}}
h2{font:600 13px/1.3 Inter,sans-serif;color:var(--mute);margin:0 0 10px}
.bars{display:grid;gap:7px;margin-bottom:22px}
.bar{display:grid;grid-template-columns:minmax(0,11em) minmax(0,1fr) 3.2em;gap:10px;align-items:center;font-size:14px;cursor:pointer;background:none;border:0;padding:0;color:inherit;text-align:left;font-family:inherit;min-height:28px}
.bar i{display:block;height:16px;background:var(--acc);border-radius:2px}
.bar b{text-align:right;font-weight:600;font-variant-numeric:tabular-nums}
.bar.on span{color:var(--acc);font-weight:600}.bar:focus-visible{outline:2px solid var(--acc);outline-offset:2px}
.figs{display:grid;gap:0;align-content:start}
.fig{border-top:1px solid var(--rule);padding:12px 0}
.fig b{display:block;font:400 34px/1.1 "Libre Caslon Text",Georgia,serif}
.fig span{color:var(--mute);font-size:14px}
.cols{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:28px}
@media(max-width:600px){.cols{grid-template-columns:minmax(0,1fr)}}
.ctl{display:flex;flex-wrap:wrap;gap:8px;padding:16px 0;position:sticky;top:0;background:var(--bg);z-index:2;border-bottom:1px solid var(--rule)}
input,select{font:inherit;font-size:16px;min-height:44px;padding:8px 10px;border:1px solid var(--rule);border-radius:6px;background:var(--bg);color:var(--ink)}
input[type=search]{flex:1 1 240px}select{flex:0 1 200px}
input:focus-visible,select:focus-visible,a:focus-visible{outline:2px solid var(--acc);outline-offset:2px}
label{display:flex;align-items:center;gap:6px;min-height:44px;color:var(--mute);font-size:15px}
label input{min-height:auto;width:18px;height:18px;accent-color:var(--acc)}
#count{color:var(--mute);font-size:14px;margin:14px 0 4px}
table{width:100%;border-collapse:collapse;margin-bottom:48px}
th{font-size:13px;font-weight:600;color:var(--mute);text-align:left;padding:10px 8px;border-bottom:1px solid var(--ink);cursor:pointer;white-space:nowrap}
td{padding:11px 8px;border-bottom:1px solid var(--rule);vertical-align:top;font-size:15px}
td a{color:var(--acc);font-weight:600;text-decoration:none}td a:hover{text-decoration:underline}
.m{color:var(--mute);font-size:13px}.new{color:var(--acc);font-weight:700;font-size:12px;margin-left:6px}
.tag{display:inline-block;font-size:12px;padding:1px 8px;border-radius:99px;background:var(--soft);margin:2px 4px 2px 0}
td.d{white-space:nowrap}
#more{font:inherit;min-height:44px;padding:8px 18px;border:1px solid var(--acc);color:var(--acc);background:none;border-radius:6px;margin:-30px 0 48px;cursor:pointer}
@media(max-width:600px){table{font-size:13px}.stack thead{display:none}.stack tr{display:grid;padding-block:10px}.stack td{display:flow-root;border:0;padding:3px 0;padding-inline-start:8em;text-align:start}.stack td::before{content:attr(data-l);float:inline-start;width:7.5em;margin-inline-start:-8em;white-space:normal;color:var(--mute)}.stack td:empty{display:none}}
</style><script>new MutationObserver(()=>{for(const c of document.querySelectorAll('.stack td:not([data-l])')){let i=0,p=c;while(p=p.previousElementSibling)i+=p.colSpan;c.dataset.l=c.closest('table').rows[0].cells[i]?.textContent||''}}).observe(document,{childList:true,subtree:true})</script></head><body>
<div class="wrap">
<header><h1 id="h">US lending jobs</h1><p class="sub" id="sub">Mortgage, consumer, private and asset-based lending, underwriting and credit · updated __UPDATED__</p></header>
<section class="top">
 <div><div class="cols"><div><h2>By category</h2><div class="bars" id="bc"></div></div><div><h2>By employer type</h2><div class="bars" id="bi"></div></div></div>
 <h2>Top states</h2><div class="bars" id="bs"></div></div>
 <div class="figs" id="figs"></div>
</section>
<div class="ctl">
 <input type="search" id="q" placeholder="Search title, company, city" aria-label="Search">
 <select id="cat" aria-label="Category"><option value="">All categories</option></select>
 <select id="inst" aria-label="Employer type"><option value="">All employer types</option></select>
 <select id="st" aria-label="State"><option value="">All states</option></select>
 <select id="src" aria-label="Source"><option value="">All sources</option></select>
 <label><input type="checkbox" id="nw"> New today</label>
 <label><input type="checkbox" id="rm"> Remote</label>
</div>
<p id="count">Loading jobs…</p>
<table class="stack"><thead><tr><th data-k="t">Title</th><th data-k="c">Employer</th><th data-k="l">Location</th><th>Category</th><th data-k="$">Salary</th><th data-k="f">First seen</th></tr></thead><tbody id="rows"></tbody></table>
<button id="more" hidden>Show more</button>
</div>
__INLINE__
<script>
{
const CATS=__CATS__,TODAY="__TODAY__",UNK="Other / unknown";
const $=id=>document.getElementById(id);
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
let D=[],sortK="f",dir=-1,shown=300;
const inst=d=>d.i||UNK;
function count(list,key){const m=new Map();list.forEach(d=>[].concat(key(d)).forEach(k=>k&&m.set(k,(m.get(k)||0)+1)));return [...m].sort((a,b)=>b[1]-a[1])}
function bars(el,pairs,sel){const mx=Math.max(1,...pairs.map(p=>p[1]));
 $(el).innerHTML=pairs.map(([k,n])=>`<button class="bar${$(sel).value===k?" on":""}" data-v="${esc(k)}"><span>${esc(k)}</span><i style="width:${(n/mx*100).toFixed(1)}%"></i><b>${n}</b></button>`).join("");
 $(el).querySelectorAll(".bar").forEach(b=>b.onclick=()=>{$(sel).value=$(sel).value===b.dataset.v?"":b.dataset.v;shown=300;render()})}
function fill(id,vals){vals.forEach(v=>$(id).add(new Option(v,v)))}
function filtered(){const q=$("q").value.toLowerCase(),c=$("cat").value,i=$("inst").value,st=$("st").value,src=$("src").value,nw=$("nw").checked,rm=$("rm").checked;
 return D.filter(d=>(!q||(d.t+" "+d.c+" "+d.l).toLowerCase().includes(q))&&(!c||d.cat.includes(c))&&(!i||inst(d)===i)&&(!st||d.s===st)&&(!src||d.src===src)&&(!nw||d.f===TODAY)&&(!rm||d.r||/remote/i.test(d.l)))}
function render(){const f=filtered();
 f.sort((a,b)=>String(a[sortK]).localeCompare(String(b[sortK]))*dir);
 bars("bc",CATS.map(c=>[c,f.filter(d=>d.cat.includes(c)).length]).filter(p=>p[1]),"cat");
 bars("bi",count(f,inst),"inst");
 bars("bs",count(f,d=>d.s).slice(0,10),"st");
 const states=new Set(f.map(d=>d.s).filter(s=>s&&s.length===2)).size,nw=f.filter(d=>d.f===TODAY).length;
 $("figs").innerHTML=[[f.length,"open jobs"],[nw,"new today"],[states,"states with openings"],[new Set(f.map(d=>d.c)).size,"employers hiring"]].map(([n,l])=>`<div class="fig"><b>${n.toLocaleString()}</b><span>${l}</span></div>`).join("");
 $("h").textContent=`${f.length.toLocaleString()} lending jobs open across ${states} states`;
 $("count").textContent=`Showing ${Math.min(shown,f.length).toLocaleString()} of ${f.length.toLocaleString()} jobs`;
 $("rows").innerHTML=f.slice(0,shown).map(d=>`<tr><td><a href="${esc(d.u)}" target="_blank" rel="noopener">${esc(d.t)}</a>${d.f===TODAY?'<span class="new">New</span>':""}<div class="m">via ${esc(d.src)}${d.p?" · posted "+esc(d.p):""}</div></td><td>${esc(d.c)}${d.i?`<div class="m">${esc(d.i)}</div>`:""}</td><td>${esc(d.l)}</td><td>${d.cat.map(x=>`<span class="tag">${esc(x)}</span>`).join("")}</td><td class="m">${esc(d.$)}</td><td class="m d">${esc(d.f)}</td></tr>`).join("");
 $("more").hidden=f.length<=shown}
function start(data){D=data;
 fill("cat",CATS);fill("inst",count(D,inst).map(p=>p[0]));fill("st",count(D,d=>d.s).map(p=>p[0]).sort());fill("src",count(D,d=>d.src).map(p=>p[0]));
 ["q","cat","inst","st","src","nw","rm"].forEach(id=>$(id).addEventListener("input",()=>{shown=300;render()}));
 document.querySelectorAll("th[data-k]").forEach(th=>th.onclick=()=>{dir=sortK===th.dataset.k?-dir:1;sortK=th.dataset.k;render()});
 $("more").onclick=()=>{shown+=300;render()};
 render()}
const inl=$("inline");
if(inl)start(JSON.parse(inl.textContent));
else fetch("jobs.json").then(r=>r.json()).then(start).catch(()=>{$("count").textContent="Could not load jobs.json."});
}
</script></body></html>
"""
