#!/usr/bin/env python3
"""Cerebro Publish: exporta las notas con tag 'publicar' a un sitio estático.

Uso:  python3 publish.py [dir_destino]        (por defecto ~/publish-site)

El sitio es autocontenido (index.html + notes.json): búsqueda, wikilinks
entre notas publicadas, backlinks y grafo, todo client-side. Solo salen del
vault las notas marcadas con el tag 'publicar'.
"""
import json
import re
import sys
from pathlib import Path

VAULT = Path("/Users/omanzano/second-brain")
TAG = "publicar"

def parse_front(text):
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        return {}, text
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    return meta, text[m.end():]

def has_tag(meta, tag):
    tags = meta.get("tags", "").strip("[]").split(",")
    tags = [t.strip().lower() for t in tags if t.strip()]
    return tag.lower() in tags

def collect():
    notes = []
    for p in sorted(VAULT.rglob("*.md")):
        if p.name == "index.md" and p.parent.name == "wiki":
            continue
        meta, body = parse_front(p.read_text(encoding="utf-8"))
        if not has_tag(meta, TAG):
            continue
        title = meta.get("title") or p.stem
        notes.append({
            "slug": re.sub(r"[^a-z0-9]+", "-", p.stem.lower()).strip("-"),
            "title": title,
            "tags": [t.strip() for t in meta.get("tags", "").strip("[]").split(",") if t.strip()],
            "file": str(p.relative_to(VAULT)),
            "body": body.strip(),
        })
    return notes

HTML = """<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Cerebro · publicación</title>
<style>
:root{--bg:#14161a;--pane:#1b1e24;--side:#101216;--fg:#e8e6e3;--dim:#8b8f98;--acc:#7aa2f7;--lnk:#7dcfff}
*{box-sizing:border-box}body{margin:0;font:15px/1.55 -apple-system,Segoe UI,system-ui,sans-serif;background:var(--bg);color:var(--fg)}
header{display:flex;gap:10px;align-items:center;padding:10px 14px;background:var(--side);border-bottom:1px solid #26292f}
h1{font-size:17px;margin:0}h1 span{color:var(--acc)}
#q{flex:1;max-width:420px;padding:7px 10px;border-radius:8px;border:1px solid #2c3037;background:var(--pane);color:var(--fg)}
button{background:var(--pane);color:var(--fg);border:1px solid #2c3037;border-radius:8px;padding:6px 10px;cursor:pointer}
main{display:flex;min-height:calc(100vh - 47px)}
aside{width:280px;min-width:220px;background:var(--side);overflow-y:auto;padding:8px}
#pane{flex:1;padding:24px 34px;overflow-y:auto}
.item{padding:8px 10px;border-radius:8px;cursor:pointer;margin-bottom:4px}
.item:hover{background:var(--pane)} .item.active{background:var(--pane)}
.item b{display:block;font-size:13.5px} .item small{color:var(--dim);font-size:11.5px}
#content{max-width:760px}
#content h1,#content h2,#content h3{color:var(--acc);margin:.9em 0 .35em}
#content pre{background:var(--pane);padding:12px;border-radius:8px;overflow:auto}
#content code{background:var(--pane);padding:1px 5px;border-radius:4px;font-size:13px}
#content blockquote{border-left:3px solid var(--acc);margin:1em 0;padding:2px 14px;color:var(--dim)}
a{color:var(--lnk)} #back{margin-top:26px;padding-top:12px;border-top:1px solid #26292f;color:var(--dim);font-size:13px}
#graph{display:none;position:fixed;inset:47px 0 0 0;background:var(--bg);width:100%}
.chip{display:inline-block;background:var(--pane);border:1px solid #2c3037;border-radius:12px;padding:1px 9px;font-size:11.5px;color:var(--dim);margin:0 6px 6px 0}
@media(max-width:700px){aside{display:none}main{position:relative}aside.open{display:block;position:absolute;inset:0;z-index:5}}
</style></head><body>
<header><button id="bMenu">☰</button><h1>Cere<span>bro</span> · publicado</h1>
<input id="q" placeholder="Buscar…"><button id="bGraph" title="Grafo">◍</button></header>
<main><aside id="side"><div id="list"></div></aside>
<div id="pane"><div id="content">Elige una nota.</div></div></main>
<canvas id="graph"></canvas>
<script>
const $=s=>document.querySelector(s);
let NOTES=[], LINKS=[], current=null, graphOn=false;
function esc(s){return (s||'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]))}
function inline(s){
  return esc(s)
    .replace(/\\[\\[([^\\]|]+)(?:\\|([^\\]]+))?\\]\\]/g,(m,t,l)=>{
      const n=NOTES.find(x=>x.title.toLowerCase()===t.trim().toLowerCase()||x.file.includes(t.trim()));
      return n?`<a href="#" data-wl="${n.slug}">${l||t}</a>`:`<span style="color:var(--dim)">${l||t}</span>`})
    .replace(/`([^`]+)`/g,'<code>$1</code>')
    .replace(/\\*\\*([^*]+)\\*\\*/g,'<b>$1</b>')
    .replace(/(?<!\\*)\\*([^*]+)\\*(?!\\*)/g,'<i>$1</i>')
    .replace(/\\[([^\\]]+)\\]\\(([^)]+)\\)/g,'<a href="$2" target="_blank">$1</a>');
}
function render(md){
  const out=[];let inCode=false,inList=false,para=[];
  const flush=()=>{if(para.length){out.push('<p>'+inline(para.join(' '))+'</p>');para=[]}};
  const endList=()=>{if(inList){out.push('</ul>');inList=false}};
  for(const l of (md||'').split('\\n')){
    if(l.startsWith('\\x60\\x60\\x60')){flush();endList();out.push(inCode?'</code></pre>':'<pre><code>');inCode=!inCode;continue}
    if(inCode){out.push(esc(l)+'\\n');continue}
    if(!l.trim()){flush();endList();continue}
    let m;
    if(m=l.match(/^###\\s+(.*)/)){flush();endList();out.push('<h3>'+inline(m[1])+'</h3>');continue}
    if(m=l.match(/^##\\s+(.*)/)){flush();endList();out.push('<h2>'+inline(m[1])+'</h2>');continue}
    if(m=l.match(/^#\\s+(.*)/)){flush();endList();out.push('<h1>'+inline(m[1])+'</h1>');continue}
    if(l.startsWith('> ')){flush();endList();out.push('<blockquote>'+inline(l.slice(2))+'</blockquote>');continue}
    if(/^\\s*[-*+]\\s+/.test(l)){flush();if(!inList){out.push('<ul>');inList=true}out.push('<li>'+inline(l.replace(/^\\s*[-*+]\\s+/,''))+'</li>');continue}
    if(/^-{3,}$/.test(l.trim())){flush();endList();out.push('<hr>');continue}
    para.push(l);
  }
  flush();endList();if(inCode)out.push('</code></pre>');
  return out.join('\\n');
}
function backlinks(n){
  return NOTES.filter(o=>o!==n&&new RegExp('\\\\[\\\\[\\\\s]*'+n.title.replace(/[.*+?^${}()|[\\]\\\\]/g,'\\\\$&'),'i').test(o.body));
}
function loadList(){
  const q=$('#q').value.trim().toLowerCase();
  const box=$('#list'); box.innerHTML='';
  NOTES.filter(n=>!q||n.title.toLowerCase().includes(q)||n.body.toLowerCase().includes(q))
   .forEach(n=>{const el=document.createElement('div');el.className='item'+(current&&current.slug===n.slug?' active':'');
    el.innerHTML=`<b>${esc(n.title)}</b><small>${esc(n.file)}</small>`;
    el.onclick=()=>open(n);box.appendChild(el)});
}
function open(n){
  current=n;graphOn=false;$('#graph').style.display='none';$('#pane').style.display='block';
  document.querySelector('aside').classList.remove('open');
  const tags=n.tags.map(t=>`<span class="chip">${esc(t)}</span>`).join('');
  const bl=backlinks(n).map(b=>`<a href="#" data-wl="${b.slug}">${esc(b.title)}</a>`).join(' · ')||'—';
  $('#content').innerHTML=tags+render(n.body)+`<div id="back">↩ Enlazan aquí: ${bl}</div>`;
  document.querySelectorAll('[data-wl]').forEach(a=>a.onclick=e=>{e.preventDefault();
    const t=NOTES.find(x=>x.slug===a.dataset.wl);if(t)open(t)});
  loadList();location.hash=n.slug;
}
function drawGraph(){
  graphOn=!graphOn;const cv=$('#graph');
  cv.style.display=graphOn?'block':'none';$('#pane').style.display=graphOn?'none':'block';
  if(!graphOn)return;
  cv.width=cv.clientWidth;cv.height=cv.clientHeight;
  const ctx=cv.getContext('2d');const W=cv.width,H=cv.height,R=Math.min(W,H)/2-70;
  const N=NOTES.length;
  const pos=NOTES.map((n,i)=>{const a=i/N*2*Math.PI-Math.PI/2;
    return n.slug===current?.slug?{x:W/2,y:H/2}:{x:W/2+R*Math.cos(a),y:H/2+R*Math.sin(a)}});
  ctx.strokeStyle='rgba(122,162,247,.35)';
  LINKS.forEach(([a,b])=>{ctx.beginPath();ctx.moveTo(pos[a].x,pos[a].y);ctx.lineTo(pos[b].x,pos[b].y);ctx.stroke()});
  pos.forEach((p,i)=>{ctx.beginPath();ctx.arc(p.x,p.y,NOTES[i]===current?7:4,0,7);
    ctx.fillStyle=NOTES[i]===current?'#7dcfff':'#7aa2f7';ctx.fill();
    ctx.fillStyle='#8b8f98';ctx.font='11px system-ui';
    ctx.fillText(NOTES[i].title.slice(0,26),p.x-30,p.y-10)});
}
fetch('notes.json').then(r=>r.json()).then(d=>{
  NOTES=d.notes;LINKS=d.links.map(([a,b])=>[NOTES.findIndex(n=>n.slug===a),NOTES.findIndex(n=>n.slug===b)])
   .filter(([a,b])=>a>=0&&b>=0);
  loadList();
  const h=location.hash.slice(1);
  const n=NOTES.find(x=>x.slug===h); if(n)open(n);
  $('#q').oninput=loadList; $('#bGraph').onclick=drawGraph;
  $('#bMenu').onclick=()=>document.querySelector('aside').classList.toggle('open');
});
</script></body></html>"""

def build(out_dir: Path):
    notes = collect()
    if not notes:
        print("sin notas marcadas 'publicar' — sitio vacío generado igualmente")
    by_slug = {n["slug"]: n for n in notes}
    links = set()
    for n in notes:
        for t in re.findall(r"\[\[([^\]|]+)", n["body"]):
            t = t.strip().lower()
            for m in notes:
                if m["slug"] != n["slug"] and (m["title"].lower() == t or t in m["file"].lower()):
                    links.add((n["slug"], m["slug"]))
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "index.html").write_text(HTML, encoding="utf-8")
    (out_dir / "notes.json").write_text(
        json.dumps({"notes": notes, "links": sorted(links)}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    print(f"exportadas {len(notes)} notas · {len(links)} enlaces → {out_dir}")
    for n in notes:
        print(" ·", n["title"])

if __name__ == "__main__":
    build(Path(sys.argv[1] if len(sys.argv) > 1 else str(Path.home() / "publish-site")))
