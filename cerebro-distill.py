#!/usr/bin/env python3
"""Destilación Cerebro — compila notas del inbox en conceptos evergreen.
Filosofía Karpathy (abr-2026): compilar, no acumular. El raw se queda intacto
y marcado como destilado; la esencia vive en wiki/concepts/.
Uso: python3 cerebro-distill.py [--dry-run] [--limit 8] [--days 3]
"""
import json, re, sys, time, urllib.request
from pathlib import Path

VAULT = Path.home() / "second-brain"
INBOX = VAULT / "wiki/inbox"
CONCEPTS = VAULT / "wiki/concepts"
STATE = Path.home() / ".cerebro/distill.json"
LOG = Path.home() / ".cerebro/logs/distill.log"
ENV = Path.home() / ".hermes/.env"
TOKEN = (Path.home() / ".cerebro/token").read_text().strip()
API = "http://127.0.0.1:8808"
MODEL = "glm-4.5-flash"


def log(msg):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    (LOG.parent / LOG.name).open("a").write(f"{time.strftime('%F %T')} {msg}\n")


def zai_key():
    for line in ENV.read_text().splitlines():
        if line.startswith("ZAI_API_KEY"):
            return line.split("=", 1)[1].strip()
    return None


def glm(prompt, key, max_tokens=1200):
    payload = json.dumps({"model": MODEL, "temperature": 0.2, "max_tokens": max_tokens,
                          "thinking": {"type": "disabled"},
                          "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request("https://api.z.ai/api/paas/v4/chat/completions", data=payload,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())["choices"][0]["message"]["content"]


def api_post(path, body):
    req = urllib.request.Request(API + path, data=json.dumps(body, ensure_ascii=False).encode(),
                                 headers={"Content-Type": "application/json", "X-Token": TOKEN})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())


def parse_fm(text):
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    fm, body = {}, text
    if m:
        body = text[m.end():]
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                fm[k.strip()] = v.strip()
    return fm, body


def mark_destilada(path, concept_title):
    text = path.read_text()
    if re.search(r"^destilada:", text, re.M):
        return
    if text.startswith("---\n"):
        end = text.index("\n---\n", 4)
        text = text[:end] + f"\ndestilada: {concept_title}" + text[end:]
    else:
        text = f"---\ndestilada: {concept_title}\n---\n" + text
    path.write_text(text)


def note_age(p):
    m = re.match(r"(\d{4}-\d{2}-\d{2})", p.name)
    if m:
        t = time.mktime(time.strptime(m.group(1), "%Y-%m-%d"))
        return (time.time() - t) / 86400
    return (time.time() - p.stat().st_mtime) / 86400


def candidates(days):
    out = []
    for p in sorted(INBOX.glob("*.md")):
        text = p.read_text()
        if re.search(r"^destilada:", text, re.M):
            continue
        fm, _ = parse_fm(text)
        if fm.get("tipo") in ("captura", "verificacion", "historico", "audio", "") or "tipo" not in fm:
            if note_age(p) >= days:
                out.append(p)
    return out


PROMPT = """Eres el compilador de un segundo cerebro personal (vault Markdown). Karpathy: "compila conocimiento, no lo almacenes".

NOTA FUENTE (ya con más de {days} días):
---
{source}
---

CONCEPTOS YA EXISTENTES en el vault:
{existing}

TAREA: extrae la ESENCIA evergreen de la nota fuente: qué saberá útil dentro de un año, lecciones, decisiones y por qué. Descarta lo efímero (fechas de "hoy", estados transitorios). Español, máximo 180 palabras, bullets.

Si el conocimiento encaja en un concepto existente de la lista, usa merge_with con su título EXACTO. Si no, crea uno nuevo con título claro en español.

Devuelve SOLO JSON:
{{"merge_with": null, "concept_title": "Título", "body": "markdown de la esencia"}}"""


def main():
    args = sys.argv[1:]
    dry = "--dry-run" in args
    limit = int(args[args.index("--limit") + 1]) if "--limit" in args else 8
    days = int(args[args.index("--days") + 1]) if "--days" in args else 3

    key = zai_key()
    if not key:
        print(json.dumps({"ok": False, "error": "sin ZAI_API_KEY"}))
        sys.exit(1)

    state = json.loads(STATE.read_text()) if STATE.exists() else {"hechas": {}}
    cands = [p for p in candidates(days) if str(p) not in state["hechas"]][:limit]
    if not cands:
        print(json.dumps({"ok": True, "destiladas": 0, "nota": "sin candidatas nuevas"}))
        return

    titles = sorted(p.stem for p in CONCEPTS.glob("*.md")) if CONCEPTS.exists() else []

    hechas, errores = 0, 0
    for src in cands:
        text = src.read_text()
        try:
            raw = glm(PROMPT.format(days=days, source=text[:6000], existing="\n".join(titles) or "(ninguno)"), key)
            m = re.search(r"\{.*\}", raw, re.S)
            if not m:
                raise ValueError(f"sin JSON en respuesta: {raw[:120]}")
            d = json.loads(m.group(0))
            merge_title = (d.get("merge_with") or "").strip()
            body = (d.get("body") or "").strip()
            title = (d.get("concept_title") or "").strip()
            if not body or (not merge_title and not title):
                raise ValueError("respuesta incompleta")

            if merge_title:
                mt = merge_title.lower()
                match = None
                for p in CONCEPTS.glob("*.md"):
                    stem_norm = re.sub(r"^\d{4}-\d{2}-\d{2}-", "", p.stem).lower()
                    if p.stem.lower() == mt or stem_norm == mt:
                        match = p
                        break
                    h1 = next((ln for ln in p.read_text().splitlines() if ln.startswith("# ")), "")
                    if h1 and mt in h1.lower():
                        match = p
                        break
                if match:
                    cur = match.read_text()
                    cur = cur.rstrip() + f"\n\n## Desde [[{src.stem}]]\n{body}\n"
                    if dry:
                        print(f"[dry] añadiría a {match.name}: {body[:80]}…")
                    else:
                        api_post("/api/save", {"path": str(match), "content": cur})
                    concepto = match.stem
                else:
                    raise ValueError(f"merge_with no encontrado: {merge_title}")
            else:
                import unicodedata
                norm = unicodedata.normalize("NFD", title.lower())
                norm = "".join(c for c in norm if unicodedata.category(c) != "Mn")
                slug = re.sub(r"[^a-z0-9]+", "-", norm).strip("-")[:50]
                fecha = time.strftime("%Y-%m-%d")
                fname = CONCEPTS / f"{fecha}-{slug}.md"
                fm_src, _ = parse_fm(text)
                tags = fm_src.get("tags", "")
                content = (f"---\ntipo: concepto\nfecha: {fecha}\nfuente: [[{src.stem}]]\n"
                           f"tags: {tags}\n---\n\n# {title}\n\n{body}\n")
                if dry:
                    print(f"[dry] crearía {fname.name}: {body[:80]}…")
                else:
                    api_post("/api/save", {"path": str(fname), "content": content})
                    titles.append(fname.stem)
                concepto = fname.stem

            if not dry:
                mark_destilada(src, concepto)
                state["hechas"][str(src)] = {"concepto": concepto, "ts": time.time()}
                STATE.parent.mkdir(parents=True, exist_ok=True)
                STATE.write_text(json.dumps(state, indent=1))
                log(f"OK {src.name} → {concepto}")
            hechas += 1
        except Exception as e:
            errores += 1
            log(f"ERROR {src.name}: {e}")
            print(f"ERROR {src.name}: {e}")

    print(json.dumps({"ok": errores == 0, "destiladas": hechas, "errores": errores,
                      "candidatas_restantes": len(candidates(days)) - hechas}, ensure_ascii=False))


if __name__ == "__main__":
    main()
