#!/usr/bin/env python3
"""Ingesta el historial de sesiones de Hermes en Cerebro como notas temáticas.

Uso: python3 ingest-sessions.py [--limit N] [--days D] [--workers 3] [--dry-run]
"""
import argparse
import json
import os
import re
import sqlite3
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HOME = Path.home()
DB = HOME / ".hermes" / "state.db"
STATE = HOME / ".cerebro" / "ingest-sessions.json"
ENVF = HOME / ".hermes" / ".env"
API = "http://127.0.0.1:8808/api/capture"

NOISE = (
    "[IMPORTANT", "[ASYNC DELEGATION", "[SYSTEM", "[OUT-OF-BAND", "You've reached",
    "RESPUESTA", "gateway hermes caido", "audio file attachment", "cache/scratch",
    "diff --git",
)


def load_key():
    for line in ENVF.read_text(errors="ignore").splitlines():
        if line.startswith("ZAI_API_KEY"):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return os.environ.get("ZAI_API_KEY", "")


def token():
    return (HOME / ".cerebro" / "token").read_text().strip()


def redact(t):
    t = re.sub(r"(?i)(password|contraseña|token|secret|api[_ -]?key)\s*[:=]\s*\S+", r"\1=[REDACTADO]", t)
    t = re.sub(r"\b[A-Za-z0-9_\-]{32,}\b", "[REDACTADO]", t)
    return t


def clean(t):
    t = (t or "").strip()
    if not t or any(t.startswith(n) for n in NOISE):
        return ""
    t = re.sub(r"\s+", " ", t)
    return redact(t)


def sessions(limit, days):
    c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    since = time.time() - days * 86400
    rows = c.execute("""
        SELECT s.id, s.started_at, s.source, s.message_count,
               SUM(CASE WHEN m.role='user' THEN 1 ELSE 0 END) AS user_msgs
        FROM sessions s JOIN messages m ON m.session_id = s.id
        WHERE s.started_at > ?
        GROUP BY s.id HAVING user_msgs >= 4
        ORDER BY s.started_at DESC
    """, (since,)).fetchall()
    return rows[:limit] if limit else rows


def transcript(c, sid, max_user=12, max_asst=5):
    rows = c.execute("SELECT role,content,timestamp FROM messages WHERE session_id=? ORDER BY timestamp", (sid,)).fetchall()
    us, astr = [], []
    for r in rows:
        if r["role"] == "user":
            t = clean(r["content"])
            if t and len(t) > 15:
                us.append(t[:400])
        elif r["role"] == "assistant":
            t = clean(r["content"])
            if t and len(t) > 80:
                astr.append(t[:500])
    us = us[:max_user] + (us[-3:] if len(us) > max_user else [])
    astr = astr[-max_asst:]
    out = "PETICIONES DE ÓSCAR:\n" + "\n".join(f"- {u}" for u in us)
    out += "\n\nRESPUESTAS/CONCLUSIONES DEL AGENTE:\n" + "\n".join(f"- {a}" for a in astr)
    return out[:9000]


PROMPT = """Convierte esta conversación en una nota de conocimiento reutilizable.

Devuelve SOLO JSON válido con esta forma:
{"skip": false, "title": "título de 4-8 palabras", "resumen": "2-3 frases",
 "hechos": ["dato o resultado concreto"], "decisiones": ["decisión tomada"],
 "aprendizajes": ["lección operativa reutilizable"], "pendientes": ["tarea abierta"],
 "tags": ["3-5 etiquetas en minúsculas"]}

Reglas:
- Si la conversación es trivial (saludos, pruebas, ruido), devuelve {"skip": true}.
- No inventes nada que no esté en el texto.
- Nada de credenciales, contraseñas ni tokens.
- Español, frases cortas.

CONVERSACIÓN:
"""


def llm(key, text, retries=2):
    payload = json.dumps({"model": "glm-4.5-flash", "temperature": 0.2, "max_tokens": 1500,
                          "thinking": {"type": "disabled"},
                          "messages": [{"role": "user", "content": PROMPT + text}]}).encode()
    for i in range(retries + 1):
        try:
            req = urllib.request.Request("https://api.z.ai/api/paas/v4/chat/completions", data=payload,
                                         headers={"Content-Type": "application/json",
                                                  "Authorization": f"Bearer {key}"})
            with urllib.request.urlopen(req, timeout=120) as r:
                raw = json.loads(r.read().decode())["choices"][0]["message"]["content"]
            m = re.search(r"\{.*\}", raw, re.S)
            return json.loads(m.group(0)) if m else {"skip": True}
        except Exception as e:
            if i == retries:
                return {"skip": True, "error": str(e)}
            time.sleep(3 * (i + 1))


def to_markdown(d, date):
    parts = [f"## Resumen\n{d.get('resumen','')}"]
    for key, head in (("hechos", "Hechos"), ("decisiones", "Decisiones"),
                      ("aprendizajes", "Aprendizajes"), ("pendientes", "Pendientes")):
        items = [x for x in d.get(key, []) if x]
        if items:
            parts.append(f"## {head}\n" + "\n".join(f"- {x}" for x in items))
    parts.append(f"\n---\n_Extraído del historial de sesiones · {date}_")
    return "\n\n".join(parts)


def post(session_date, d):
    body = json.dumps({"text": to_markdown(d, session_date), "title": d["title"][:90],
                       "tags": d.get("tags", []) + ["historico"], "source": "historial",
                       "tipo": "historico"}, ensure_ascii=False).encode()
    req = urllib.request.Request(API, data=body, headers={"Content-Type": "application/json",
                                                          "X-Token": token()})
    return json.loads(urllib.request.urlopen(req, timeout=20).read().decode())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--days", type=int, default=200)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    STATE.parent.mkdir(parents=True, exist_ok=True)
    done = json.loads(STATE.read_text()) if STATE.exists() else {}
    key = load_key()
    if not key and not a.dry_run:
        sys.exit("sin ZAI_API_KEY")

    rows = sessions(a.limit, a.days)
    c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    todo = [r for r in rows if r["id"] not in done]
    print(f"sesiones candidatas: {len(rows)} · pendientes: {len(todo)}")
    ok = skipped = 0
    t0 = time.time()

    def work(r):
        cc = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        cc.row_factory = sqlite3.Row
        try:
            txt = transcript(cc, r["id"])
        finally:
            cc.close()
        if len(txt) < 400:
            return r, {"skip": True, "why": "corto"}
        return r, llm(key, txt)

    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        for r, d in ex.map(work, todo):
            date = time.strftime("%Y-%m-%d", time.localtime(r["started_at"]))
            if d.get("skip") or not d.get("title"):
                skipped += 1
                done[r["id"]] = {"skip": True, "date": date}
                continue
            if a.dry_run:
                print(f"[dry] {d['title']} · {date}")
            else:
                try:
                    res = post(date, d)
                    done[r["id"]] = {"path": res.get("path"), "date": date}
                    ok += 1
                    print(f"OK {date} {d['title']} -> {Path(res.get('path','')).name}")
                except Exception as e:
                    print(f"ERR {date} {d['title']}: {e}")
            STATE.write_text(json.dumps(done, ensure_ascii=False, indent=1))

    print(f"\ncreadas {ok} · descartadas {skipped} · {round(time.time()-t0,1)}s")


if __name__ == "__main__":
    main()
