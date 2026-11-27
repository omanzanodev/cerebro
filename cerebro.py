#!/usr/bin/env python3
"""Cerebro — cerebro personal de Óscar.

Vault Markdown + búsqueda FTS5 + API para agentes + historial git.
Sin dependencias externas (stdlib).
"""
import argparse
import array
import fcntl
import hashlib
import json
import mimetypes
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import threading
import time
import urllib.request
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

HOME = Path.home()
VAULTS = [Path(p).expanduser() for p in os.environ.get("CEREBRO_VAULTS", str(HOME / "second-brain")).split(":") if p]
DB_PATH = Path(os.environ.get("CEREBRO_DB", HOME / ".cerebro" / "index.db"))
TOKEN_FILE = Path(os.environ.get("CEREBRO_TOKEN_FILE", HOME / ".cerebro" / "token"))
TRASH = Path(os.environ.get("CEREBRO_TRASH", HOME / ".cerebro" / "trash"))
GIT_LOCK = HOME / ".cerebro" / "git.lock"
LOG_DIR = Path(os.environ.get("CEREBRO_LOGS", HOME / ".cerebro" / "logs"))
UI = Path(__file__).parent / "ui" / "app.html"
WIKILINK = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|([^\]]+))?\]\]")
MDLINK = re.compile(r"\[([^\]]+)\]\(([^)]+\.md)\)")
H1 = re.compile(r"^#\s+(.+)$", re.M)
FM = re.compile(r"\A---\n(.*?)\n---\n", re.S)

lock = threading.Lock()


# ---------------------------------------------------------------- utilidades

def log(msg):
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        f = LOG_DIR / "cerebro.log"
        if f.exists() and f.stat().st_size > 5_000_000:
            f.replace(LOG_DIR / "cerebro.log.1")
        with open(f, "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
        pass


def get_token():
    if TOKEN_FILE.exists():
        return TOKEN_FILE.read_text().strip()
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    tok = secrets.token_urlsafe(24)
    TOKEN_FILE.write_text(tok)
    TOKEN_FILE.chmod(0o600)
    return tok


def parse_front(text):
    m = FM.match(text)
    meta = {}
    if m:
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip().lower()] = v.strip()
    return meta


def parse_tags(meta):
    raw = meta.get("tags", "")
    if raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1]
    return [t.strip().strip("'\"") for t in raw.split(",") if t.strip()]


def note_title(path: Path, text: str) -> str:
    body = FM.sub("", text, count=1)
    m = H1.search(body)
    return m.group(1).strip() if m else path.stem


def slugify(s):
    s = s.strip().lower()
    for a, b in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u"), ("ñ", "n"), ("ü", "u")):
        s = s.replace(a, b)
    s = re.sub(r"[^a-z0-9\s-]", "", s)
    return re.sub(r"\s+", "-", s).strip("-")[:60] or "nota"


def get_tokens():
    f = HOME / ".cerebro" / "tokens.json"
    if f.exists():
        try:
            return json.loads(f.read_text())
        except Exception:
            return {}
    return {}


def git(cmd, cwd, timeout=20):
    try:
        r = subprocess.run(["git"] + cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout + r.stderr).strip()
    except Exception as e:
        return 1, str(e)


def git_init(vault):
    if not (vault / ".git").exists():
        git(["init", "-q"], vault)
        (vault / ".gitignore").write_text(".obsidian/\n.DS_Store\n")
        git(["add", "-A"], vault)
        git(["-c", "user.name=Cerebro", "-c", "user.email=cerebro@local", "commit", "-qm", "estado inicial"], vault)


def git_commit(vault, msg):
    git_init(vault)
    GIT_LOCK.parent.mkdir(parents=True, exist_ok=True)
    with open(GIT_LOCK, "a+") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            for intento in range(1, 6):
                git(["add", "-A"], vault)
                code, out = git(["-c", "user.name=Cerebro", "-c", "user.email=cerebro@local", "commit", "-qm", msg], vault)
                if code == 0 or "nothing to commit" in out:
                    return
                if ("index.lock" in out or "cannot lock ref" in out or "unable to create" in out) and intento < 5:
                    time.sleep(0.4 * intento)
                    continue
                log(f"git commit falló: {out[:200]}")
                return
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)


# ------------------------------------------------------------------- índice

def db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=20)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    return c


def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS notes(
            path TEXT PRIMARY KEY, title TEXT, body TEXT, mtime REAL, size INTEGER,
            folder TEXT, vault TEXT, tipo TEXT, tags TEXT
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(
            path UNINDEXED, title, body, tokenize="unicode61 remove_diacritics 2"
        );
        CREATE TABLE IF NOT EXISTS links(src TEXT, dst TEXT, PRIMARY KEY(src,dst));
        CREATE TABLE IF NOT EXISTS reads(
            ts REAL, path TEXT, agent TEXT, q TEXT
        );
        """)
        cols = {r["name"] for r in c.execute("PRAGMA table_info(notes)")}
        for col, ddl in (("size", "INTEGER"), ("vault", "TEXT"), ("tipo", "TEXT"), ("tags", "TEXT")):
            if col not in cols:
                c.execute(f"ALTER TABLE notes ADD COLUMN {col} {ddl}")


def index_file(c, p: Path):
    text = p.read_text(encoding="utf-8", errors="replace")
    st = p.stat()
    meta = parse_front(text)
    tags = parse_tags(meta)
    title = note_title(p, text)
    vault = next((v for v in VAULTS if str(p).startswith(str(v.resolve()))), p.parent)
    c.execute("INSERT OR REPLACE INTO notes(path,title,body,mtime,size,folder,vault,tipo,tags) VALUES(?,?,?,?,?,?,?,?,?)",
              (str(p), title, text, st.st_mtime, st.st_size, str(p.parent), str(vault),
               meta.get("tipo", ""), ",".join(tags)))
    c.execute("DELETE FROM fts WHERE path=?", (str(p),))
    c.execute("INSERT INTO fts(path,title,body) VALUES(?,?,?)", (str(p), title, " ".join(tags) + " " + text))


def rebuild_links(c):
    c.execute("DELETE FROM links")
    by_name = {}
    for r in c.execute("SELECT path,title FROM notes"):
        pp = Path(r["path"])
        by_name[pp.stem.lower()] = r["path"]
        by_name[pp.name.lower()] = r["path"]
        if r["title"]:
            by_name[r["title"].lower()] = r["path"]
    for r in c.execute("SELECT path,body FROM notes"):
        src, targets = r["path"], set()
        for m in WIKILINK.finditer(r["body"]):
            k = m.group(1).strip().lower()
            if k in by_name:
                targets.add(by_name[k])
        for m in MDLINK.finditer(r["body"]):
            t = (Path(src).parent / m.group(2)).resolve()
            if t.exists():
                targets.add(str(t))
        for t in targets:
            if t != src:
                c.execute("INSERT OR IGNORE INTO links(src,dst) VALUES(?,?)", (src, t))


def files_in_vaults():
    out = []
    for v in VAULTS:
        if v.exists():
            out += [p.resolve() for p in v.rglob("*.md")
                    if ".obsidian" not in p.parts and ".trash" not in p.parts and ".git" not in p.parts]
    return out


def scan(incremental=True):
    t0 = time.time()
    changed = 0
    with lock, db() as c:
        known = {r["path"]: (r["mtime"] or 0, r["size"] or -1) for r in c.execute("SELECT path,mtime,size FROM notes")}
        seen = set()
        for p in files_in_vaults():
            try:
                st = p.stat()
            except OSError:
                continue
            key = str(p)
            seen.add(key)
            if incremental and key in known and abs(known[key][0] - st.st_mtime) < 1e-6 and known[key][1] == st.st_size:
                continue
            try:
                index_file(c, p)
                changed += 1
            except Exception as e:
                log(f"index {p}: {e}")
        for path in list(known):
            if path not in seen:
                c.execute("DELETE FROM notes WHERE path=?", (path,))
                c.execute("DELETE FROM fts WHERE path=?", (path,))
                changed += 1
        if changed:
            rebuild_links(c)
    if not incremental:
        threading.Thread(target=emb_worker, daemon=True).start()
    return {"cambiadas": changed, "notas": len(seen), "segundos": round(time.time() - t0, 3)}


def watcher():
    while True:
        try:
            if scan(True)["cambiadas"]:
                for v in VAULTS:
                    if v.exists():
                        git_commit(v, f"auto: cambio externo {time.strftime('%Y-%m-%d %H:%M')}")
        except Exception as e:
            log(f"watcher: {e}")
        time.sleep(3)


# ------------------------------------------------------------------ lecturas

def fts_query(q):
    toks = [t for t in re.split(r"\s+", q.strip()) if t]
    return " ".join('"' + t.replace('"', "") + '"*' for t in toks)


def search(q, tag=None, folder=None, limit=40):
    with db() as c:
        if q.strip():
            sql = ("SELECT n.path,n.title,n.folder,n.tipo,n.tags, snippet(fts,2,'','','…',12) snip, bm25(fts) rank "
                   "FROM fts JOIN notes n ON n.path=fts.path WHERE fts MATCH ?")
            args = [fts_query(q)]
        else:
            sql = ("SELECT n.path,n.title,n.folder,n.tipo,n.tags, substr(replace(n.body,char(10),' '),1,160) snip, 0 rank "
                   "FROM notes n WHERE 1=1")
            args = []
        if tag:
            sql += " AND (','||n.tags||',') LIKE ?"
            args.append(f"%,{tag},%")
        if folder:
            sql += " AND n.folder LIKE ?"
            args.append(f"%{folder}%")
        sql += " ORDER BY rank LIMIT ?" if q.strip() else " ORDER BY n.mtime DESC LIMIT ?"
        args.append(limit)
        return [dict(r) for r in c.execute(sql, args)]


EXPAND_PROMPT = ("Genera 6 términos o sinónimos de búsqueda en español para encontrar notas sobre: %s\n"
                 "Incluye sinónimos, variantes morfológicas y términos técnicos equivalentes.\n"
                 "Devuelve SOLO un array JSON de strings, sin explicación.")


def expand_query(q):
    key = _zai_key()
    if not key:
        return []
    try:
        with db() as c:
            row = c.execute("SELECT terms FROM query_cache WHERE q=?", (q.lower(),)).fetchone()
            if row:
                return json.loads(row["terms"])
    except sqlite3.Error:
        pass
    try:
        payload = json.dumps({"model": "glm-4.5-flash", "temperature": 0.3, "max_tokens": 200,
                              "thinking": {"type": "disabled"},
                              "messages": [{"role": "user", "content": EXPAND_PROMPT % q}]}).encode()
        req = urllib.request.Request("https://api.z.ai/api/paas/v4/chat/completions", data=payload,
                                     headers={"Content-Type": "application/json",
                                              "Authorization": f"Bearer {key}"})
        with urllib.request.urlopen(req, timeout=25) as r:
            raw = json.loads(r.read().decode())["choices"][0]["message"]["content"]
        m = re.search(r"\[.*\]", raw, re.S)
        terms = json.loads(m.group(0)) if m else []
        terms = [str(t).strip() for t in terms if str(t).strip()][:8]
        with db() as c:
            c.execute("CREATE TABLE IF NOT EXISTS query_cache(q TEXT PRIMARY KEY, terms TEXT, ts REAL)")
            c.execute("INSERT OR REPLACE INTO query_cache VALUES(?,?,?)", (q.lower(), json.dumps(terms), time.time()))
        return terms
    except Exception as e:
        log(f"expand: {e}")
        return []


EMB_URL = os.environ.get("CEREBRO_EMB_URL", "http://100.95.12.30:8810/embed")
_emb_lock = threading.Lock()
_emb_running = False


def _embed(texts):
    """Pide embeddings al servidor de Hugo; None si no está disponible."""
    try:
        req = urllib.request.Request(EMB_URL, data=json.dumps({"texts": texts[:64]}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=4) as r:
            return json.loads(r.read().decode()).get("embeddings")
    except Exception:
        return None


def _note_hash(path, title, body):
    return hashlib.sha256(f"{path}|{title or ''}|{(body or '')[:2000]}".encode()).hexdigest()


def emb_worker():
    """Indexa en background las notas sin embedding o con contenido cambiado."""
    global _emb_running
    with _emb_lock:
        if _emb_running:
            return
        _emb_running = True
    try:
        with db() as c:
            c.execute("CREATE TABLE IF NOT EXISTS emb(path TEXT PRIMARY KEY, h TEXT, vec BLOB)")
            notes = {r["path"]: (r["title"] or "", r["body"] or "")
                     for r in c.execute("SELECT path,title,body FROM notes")}
            have = {r["path"]: r["h"] for r in c.execute("SELECT path,h FROM emb")}
        todo = [(p, t, b) for p, (t, b) in notes.items() if have.get(p) != _note_hash(p, t, b)]
        if not todo:
            return
        for i in range(0, len(todo), 16):
            batch = todo[i:i + 16]
            vecs = _embed([f"{t}\n{b[:1500]}" for _, t, b in batch])
            if not vecs:
                log(f"emb: servidor no disponible ({len(todo)} pendientes)")
                return
            with db() as c:
                for (p, t, b), v in zip(batch, vecs):
                    c.execute("INSERT OR REPLACE INTO emb VALUES(?,?,?)",
                              (p, _note_hash(p, t, b), array.array("f", v).tobytes()))
        log(f"emb: {len(todo)} notas indexadas")
    except Exception as e:
        log(f"emb worker: {e}")
    finally:
        with _emb_lock:
            _emb_running = False


def emb_search(q, max_add=10):
    """Resultados por sim coseno; lista de notas o [] si no hay embeddings."""
    try:
        qv = _embed([q])
        if not qv:
            return []
        qvec = qv[0]
        with db() as c:
            c.execute("CREATE TABLE IF NOT EXISTS emb(path TEXT PRIMARY KEY, h TEXT, vec BLOB)")
            rows = c.execute("SELECT path, vec FROM emb").fetchall()
        sims = []
        for r in rows:
            v = array.array("f")
            v.frombytes(r["vec"])
            if len(v) == len(qvec):
                sims.append((sum(a * b for a, b in zip(qvec, v)), r["path"]))
        sims.sort(reverse=True)
        out = []
        for sim, path in sims:
            if len(out) >= max_add:
                break
            n = note(path)
            if n:
                n["snip"] = (n.get("body") or "")[:160]
                n["rank"] = 9
                n["_sim"] = round(sim, 3)
                out.append(n)
        return out
    except Exception as e:
        log(f"emb search: {e}")
        return []


def match_search(match, tag=None, folder=None, limit=40):
    with db() as c:
        sql = ("SELECT n.path,n.title,n.folder,n.tipo,n.tags, snippet(fts,2,'','','…',12) snip, bm25(fts) rank "
               "FROM fts JOIN notes n ON n.path=fts.path WHERE fts MATCH ?")
        args = [match]
        if tag:
            sql += " AND (','||n.tags||',') LIKE ?"
            args.append(f"%,{tag},%")
        if folder:
            sql += " AND n.folder LIKE ?"
            args.append(f"%{folder}%")
        sql += " ORDER BY rank LIMIT ?"
        args.append(limit)
        return [dict(r) for r in c.execute(sql, args)]


STOP = {"como", "para", "con", "que", "del", "los", "las", "una", "uno", "mas", "por", "sin",
        "sobre", "este", "esta", "mis", "mi", "the", "and"}


def prefix_match(text):
    words = [w for w in re.split(r"[^\wáéíóúñü]+", text.lower()) if len(w) > 2 and w not in STOP]
    if not words:
        return ""
    return " OR ".join('"' + (w[:4] if len(w) > 4 else w) + '"*' for w in words[:8])


def rerank(rows, q, limit):
    words = [w for w in re.split(r"[^\wáéíóúñü]+", q.lower()) if len(w) > 2 and w not in STOP]
    stems = [(w[:4] if len(w) > 4 else w) for w in words[:8]]
    if not stems:
        return rows[:limit]
    with db() as c:
        for r in rows:
            row = c.execute("SELECT body FROM notes WHERE path=?", (r["path"],)).fetchone()
            body = (row["body"] if row else "").lower()
            title = (r.get("title") or "").lower()
            r["_score"] = sum(1 for s in stems if s in title or s in body)
    rows.sort(key=lambda r: (-r["_score"], r.get("rank", 0)))
    for r in rows:
        r.pop("_score", None)
    return rows[:limit]


def search_hybrid(q, tag=None, folder=None, limit=40):
    base = search(q, tag, folder, limit)
    if not q.strip():
        return base
    if len(base) < 3:
        merged, seen = list(base), {r["path"] for r in base}
        pm = prefix_match(q)
        if pm:
            for r in match_search(pm, tag, folder, limit):
                if r["path"] not in seen:
                    merged.append(r)
                    seen.add(r["path"])
        if len(merged) >= 3 and len(q.split()) >= 2:
            terms = expand_query(q)
            if terms:
                pm2 = prefix_match(" ".join(terms))
                if pm2:
                    for r in match_search(pm2, tag, folder, limit):
                        if r["path"] not in seen:
                            merged.append(r)
                            seen.add(r["path"])
        head = rerank(merged, q, limit)
    else:
        head = base
    tail = [r for r in emb_search(q, max_add=8) if r["path"] not in {x["path"] for x in head}]
    return head + tail[: max(0, limit - len(head))]


def note(path):
    with db() as c:
        r = c.execute("SELECT * FROM notes WHERE path=?", (path,)).fetchone()
        if not r:
            return None
        back = [dict(x) for x in c.execute(
            "SELECT n.path,n.title FROM links l JOIN notes n ON n.path=l.src WHERE l.dst=? ORDER BY n.title", (path,))]
        outs = [dict(x) for x in c.execute(
            "SELECT n.path,n.title FROM links l JOIN notes n ON n.path=l.dst WHERE l.src=? ORDER BY n.title", (path,))]
    d = dict(r)
    d["backlinks"], d["outlinks"] = back, outs
    return d


def graph():
    with db() as c:
        return {"nodes": [dict(x) for x in c.execute("SELECT path,title,folder FROM notes")],
                "edges": [dict(x) for x in c.execute("SELECT src,dst FROM links")]}


def tags():
    with db() as c:
        out = {}
        for r in c.execute("SELECT tags FROM notes WHERE tags IS NOT NULL AND tags<>''"):
            for t in r["tags"].split(","):
                if t:
                    out[t] = out.get(t, 0) + 1
        return [{"tag": k, "n": v} for k, v in sorted(out.items(), key=lambda x: -x[1])]


def tree():
    counts = {}
    for p in files_in_vaults():
        rel = None
        for v in VAULTS:
            try:
                rel = str(p.relative_to(v.resolve()))
                break
            except ValueError:
                continue
        if rel is None:
            continue
        folder = str(Path(rel).parent)
        counts[folder] = counts.get(folder, 0) + 1
    return [{"folder": k, "n": v} for k, v in sorted(counts.items())]


# ---------------------------------------------------------------- escrituras

def inside_vault(p: Path):
    return any(str(p.resolve()).startswith(str(v.resolve())) for v in VAULTS)


def is_raw(p):
    """Nota marcada como raw (fuente original inmutable)."""
    try:
        head = p.read_text(encoding="utf-8")[:800]
    except OSError:
        return False
    return bool(re.search(r"^inmutable:\s*true\s*$", head, re.M))


def save(path, content, commit=True, force=False):
    p = Path(path).resolve()
    if not inside_vault(p):
        raise ValueError("fuera del vault")
    if p.exists() and not force and is_raw(p) and p.read_text(encoding="utf-8") != content:
        raise ValueError("nota raw inmutable: no se edita. Crea un concepto o usa force para forzar")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    scan(True)
    if commit:
        for v in VAULTS:
            if str(p).startswith(str(v.resolve())):
                git_commit(v, f"edita: {p.name}")
    return {"ok": True, "path": str(p)}


def capture(text, title=None, tags_list=None, source="telegram", tipo="captura"):
    text = (text or "").strip()
    if not text:
        raise ValueError("texto vacío")
    first = text.splitlines()[0].lstrip("# ").strip()
    title = (title or first or "Captura")[:90]
    lines = text.splitlines()
    if lines and lines[0].startswith("# "):
        lines = lines[1:]
        while lines and not lines[0].strip():
            lines = lines[1:]
    text = "\n".join(lines).strip()
    h = hashlib.sha256(" ".join(text.lower().split()).encode()).hexdigest()
    with db() as c:
        c.execute("CREATE TABLE IF NOT EXISTS dedup(hash TEXT PRIMARY KEY, path TEXT, ts REAL)")
        row = c.execute("SELECT path FROM dedup WHERE hash=?", (h,)).fetchone()
        if row and Path(row["path"]).exists():
            return {"ok": True, "dedup": True, "path": row["path"]}
    now = time.localtime()
    path = VAULTS[0] / "wiki" / "inbox" / f"{time.strftime('%Y-%m-%d-%H%M', now)}-{slugify(title)}.md"
    tagline = ", ".join(tags_list) if tags_list else ""
    body = ("---\n" f"tipo: {tipo}\nfecha: {time.strftime('%Y-%m-%d %H:%M', now)}\n"
            f"origen: {source}\ninmutable: true\n" + (f"tags: [{tagline}]\n" if tagline else "") + "---\n\n"
            f"# {title}\n\n{text}\n")
    res = save(str(path), body)
    with db() as c:
        c.execute("CREATE TABLE IF NOT EXISTS dedup(hash TEXT PRIMARY KEY, path TEXT, ts REAL)")
        c.execute("INSERT OR REPLACE INTO dedup VALUES(?,?,?)", (h, res.get("path", str(path)), time.time()))
    return res


def delete(path, force=False):
    p = Path(path).resolve()
    if not inside_vault(p):
        raise ValueError("fuera del vault")
    if p.exists() and not force and is_raw(p):
        raise ValueError("nota raw inmutable: no se borra (usa force)")
    TRASH.mkdir(parents=True, exist_ok=True)
    dest = TRASH / f"{time.strftime('%Y%m%d-%H%M%S')}-{p.name}"
    shutil.move(str(p), str(dest))
    scan(True)
    for v in VAULTS:
        if str(p).startswith(str(v.resolve())):
            git_commit(v, f"borra: {p.name}")
    return {"ok": True, "trash": str(dest)}


def rename(path, new_name, force=False):
    p = Path(path).resolve()
    if not inside_vault(p):
        raise ValueError("fuera del vault")
    if p.exists() and not force and is_raw(p):
        raise ValueError("nota raw inmutable: no se renombra (usa force)")
    new_name = (new_name or "").strip()
    if new_name.lower().endswith(".md"):
        new_name = new_name[:-3]
    if not new_name:
        raise ValueError("nombre vacío")
    dest = p.parent / f"{slugify(new_name)}.md"
    if dest.exists() and dest != p:
        raise ValueError("ya existe una nota con ese nombre")
    had = p.read_text(encoding="utf-8") if p.exists() else ""
    old_stem = p.stem
    old_title = note_title(p, had) if had else old_stem
    p.rename(dest)
    variants = {old_stem, old_title, slugify(old_title), old_title.lower()}
    pattern = re.compile(r"\[\[(" + "|".join(re.escape(v) for v in variants if v) + r")([#|\]])", re.I)
    for f in files_in_vaults():
        try:
            t = f.read_text(encoding="utf-8")
        except OSError:
            continue
        nt = pattern.sub(lambda m: f"[[{new_name}{m.group(2)}", t)
        if nt != t:
            f.write_text(nt, encoding="utf-8")
    scan(True)
    for v in VAULTS:
        if str(dest).startswith(str(v.resolve())):
            git_commit(v, f"renombra: {old_stem} -> {dest.stem}")
    return {"ok": True, "path": str(dest)}


def history(path):
    p = Path(path).resolve()
    if not inside_vault(p):
        raise ValueError("fuera del vault")
    for v in VAULTS:
        if str(p).startswith(str(v.resolve())):
            git_init(v)
            code, out = git(["log", "--follow", "--pretty=%h|%ad|%s", "--date=iso", "--", str(p)], v)
            return {"ok": True, "commits": [l.split("|", 2) for l in out.splitlines() if l]}
    raise ValueError("vault no encontrado")


def restore(path, h):
    if not re.fullmatch(r"[0-9a-fA-F]{6,40}", h or ""):
        raise ValueError("hash inválido")
    p = Path(path).resolve()
    if not inside_vault(p):
        raise ValueError("fuera del vault")
    for v in VAULTS:
        if str(p).startswith(str(v.resolve())):
            code, out = git(["checkout", h, "--", str(p)], v)
            if code != 0:
                raise ValueError(out[:200])
            scan(True)
            git_commit(v, f"restaura {p.name} a {h[:8]}")
            return {"ok": True, "path": str(p)}
    raise ValueError("vault no encontrado")


def autolink(path):
    n = note(path)
    if not n:
        raise ValueError("no existe")
    body = n["body"] or ""
    if "## Relacionadas" in body:
        return {"ok": True, "skipped": "ya tiene sección"}
    text = (n["title"] + "\n" + body[:500]).lower()
    words = list(dict.fromkeys(w for w in re.split(r"[^\wáéíóúñü]+", text) if len(w) > 4 and w not in STOP))[:12]
    scored = []
    with db() as c:
        for r in c.execute("SELECT path,title,body FROM notes WHERE path<>?", (path,)):
            t = (r["title"] or "").lower()
            b = (r["body"] or "").lower()[:2000]
            s = sum(1 for w in words if w in t or w in b)
            if s >= 2:
                scored.append((s, r["path"], r["title"]))
    scored.sort(reverse=True)
    top = scored[:3]
    if not top:
        return {"ok": True, "skipped": "sin relacionadas"}
    new = body.rstrip() + "\n\n## Relacionadas\n" + "\n".join(f"- [[{t}]]" for _, _, t in top) + "\n"
    save(path, new, commit=False, force=True)
    return {"ok": True, "añadidas": [t for _, _, t in top]}


def autolink_all():
    hechos, saltados = 0, 0
    for r in files_in_vaults():
        try:
            res = autolink(str(r))
        except Exception as e:
            log(f"autolink {r}: {e}")
            continue
        if res.get("skipped"):
            saltados += 1
        else:
            hechos += 1
    for v in VAULTS:
        if v.exists():
            git_commit(v, "autolink: enlaces automáticos")
    scan(True)
    return {"ok": True, "con_enlaces": hechos, "saltadas": saltados}


# ------------------------------------------------------------------ preguntar

def _zai_key():
    for f in [HOME / ".hermes" / ".env", HOME / ".dsh" / "zai.env"]:
        if f.exists():
            for line in f.read_text(errors="ignore").splitlines():
                if line.strip().startswith("ZAI_API_KEY"):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    return os.environ.get("ZAI_API_KEY", "")


def ask(q, k=6):
    hits = search_hybrid(q, limit=k)
    if not hits:
        return {"answer": "No hay nada en el cerebro sobre eso.", "sources": []}
    ctx = []
    for h in hits:
        n = note(h["path"])
        body = FM.sub("", n["body"], count=1)[:1800]
        ctx.append(f"### {n['title']} ({h['path']})\n{body}")
    prompt = ("Eres el cerebro personal de Óscar. Responde SOLO con lo que dicen las notas. "
              "Si falta información, dilo. Cita las notas por su título entre corchetes.\n\n"
              "NOTAS:\n\n" + "\n\n".join(ctx) + f"\n\nPREGUNTA: {q}")
    key = _zai_key()
    sources = [{"path": h["path"], "title": h["title"]} for h in hits]
    if not key:
        return {"answer": "Sin clave de modelo configurada. Estas son las notas relevantes:", "sources": sources}
    try:
        payload = json.dumps({"model": "glm-4.5-flash", "temperature": 0.2, "max_tokens": 900,
                              "messages": [{"role": "user", "content": prompt}]}).encode()
        req = urllib.request.Request("https://api.z.ai/api/paas/v4/chat/completions", data=payload,
                                     headers={"Content-Type": "application/json",
                                              "Authorization": f"Bearer {key}"})
        with urllib.request.urlopen(req, timeout=90) as r:
            data = json.loads(r.read().decode())
        return {"answer": data["choices"][0]["message"]["content"], "sources": sources}
    except Exception as e:
        log(f"ask: {e}")
        return {"answer": f"No pude consultar el modelo ({e}). Estas son las notas relevantes:", "sources": sources}


# --------------------------------------------------------------------- HTTP

# ── Federación: consultar otros cerebros (peers) ──────────────────────────
PEERS_FILE = HOME / ".cerebro" / "peers.json"

def load_peers():
    """[{name, url, token}, ...] en ~/.cerebro/peers.json (permisos 600)."""
    try:
        data = json.loads(PEERS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []

def peer_search(peer, q, tag=None, timeout=4):
    """Busca en un cerebro remoto. Degradación silenciosa, como _embed."""
    import urllib.request, urllib.parse
    params = {"q": q}
    if tag:
        params["tag"] = tag
    url = peer["url"].rstrip("/") + "/api/search?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"X-Token": peer["token"]})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    return data.get("results", [])

def federated_search(q, tag=None, folder=None):
    """Búsqueda federada de SOLO LECTURA: local primero, luego fan-out a peers."""
    out = {"results": search_hybrid(q, tag, folder), "sources": {"local": None}}
    out["sources"]["local"] = len(out["results"])
    for peer in load_peers():
        name = peer.get("name", peer.get("url", "?"))
        try:
            res = peer_search(peer, q, tag)
            for r in res[:10]:
                r["peer"] = name
            out["results"] += res[:10]
            out["sources"][name] = len(res)
        except Exception as e:
            log(f"peer {name}: {e}")
            out["sources"][name] = f"error: {e}"
    return out


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        pass

    def _auth(self):
        tok = get_token()
        hdr = self.headers.get("X-Token") or ""
        auth = self.headers.get("Authorization") or ""
        if auth.startswith("Bearer "):
            hdr = auth[7:]
        hdr = hdr.strip()
        cookie = SimpleCookie(self.headers.get("Cookie") or "")
        ck = cookie["cerebro_token"].value if "cerebro_token" in cookie else ""
        valid = {tok} | set(get_tokens().values())
        self.agent = "desconocido"
        for name, t in get_tokens().items():
            if hdr == t or ck == t:
                self.agent = name
                return True
        return hdr == tok or ck == tok

    def _guard(self):
        if not self._auth():
            self._send(401, {"error": "token requerido"})
            return False
        return True

    def do_GET(self):
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        try:
            if u.path in ("/", "/index.html"):
                return self._send(200, UI.read_bytes(), "text/html; charset=utf-8")
            if u.path == "/health":
                with db() as c:
                    n = c.execute("SELECT count(*) FROM notes").fetchone()[0]
                return self._send(200, {"status": "ok", "notas": n})
            if u.path == "/files":
                if not self._guard():
                    return
                p = Path(unquote(qs.get("path", [""])[0]))
                if not p.is_absolute():
                    p = VAULTS[0] / p
                p = p.resolve()
                if not inside_vault(p) or not p.is_file():
                    return self._send(404, {"error": "no existe"})
                return self._send(200, p.read_bytes(), mimetypes.guess_type(p.name)[0] or "application/octet-stream")
            if not self._guard():
                return
            if u.path == "/api/search":
                return self._send(200, {"results": search_hybrid(qs.get("q", [""])[0], qs.get("tag", [None])[0],
                                                                qs.get("folder", [None])[0])})
            if u.path == "/api/federated":
                return self._send(200, federated_search(qs.get("q", [""])[0], qs.get("tag", [None])[0],
                                                         qs.get("folder", [None])[0]))
            if u.path == "/api/note":
                n = note(qs.get("path", [""])[0])
                if n:
                    try:
                        with db() as c:
                            c.execute("INSERT INTO reads(ts, path, agent) VALUES (?,?,?)",
                                      (time.time(), n["path"], getattr(self, "agent", "desconocido")))
                    except sqlite3.Error:
                        pass
                    return self._send(200, n)
                return self._send(404, {"error": "no existe"})
            if u.path == "/api/graph":
                return self._send(200, graph())
            if u.path == "/api/recent":
                return self._send(200, {"results": search("", limit=30)})
            if u.path == "/api/tags":
                return self._send(200, {"tags": tags()})
            if u.path == "/api/tree":
                return self._send(200, {"folders": tree()})
            if u.path == "/api/history":
                return self._send(200, history(qs.get("path", [""])[0]))
            if u.path == "/api/ask":
                try:
                    with db() as c:
                        c.execute("INSERT INTO reads(ts, agent, q) VALUES (?,?,?)",
                                  (time.time(), getattr(self, "agent", "desconocido"), qs.get("q", [""])[0][:200]))
                except sqlite3.Error:
                    pass
                return self._send(200, ask(qs.get("q", [""])[0]))
            if u.path == "/api/usage":
                days = int(qs.get("days", ["30"])[0] or 30)
                since = time.time() - days * 86400
                with db() as c:
                    opens = c.execute("SELECT count(*) FROM reads WHERE path IS NOT NULL AND ts>=?",
                                      (since,)).fetchone()[0]
                    asks = c.execute("SELECT count(*) FROM reads WHERE q IS NOT NULL AND ts>=?",
                                     (since,)).fetchone()[0]
                    by_day = [{"dia": d, "aperturas": n} for d, n in c.execute(
                        "SELECT date(ts,'unixepoch','localtime') d, count(*) n FROM reads "
                        "WHERE path IS NOT NULL AND ts>=? GROUP BY d ORDER BY d", (since,))]
                    top = [{"titulo": t, "aperturas": n} for t, n in c.execute(
                        "SELECT n.title t, count(*) n FROM reads r JOIN notes n ON n.path=r.path "
                        "WHERE r.ts>=? GROUP BY r.path ORDER BY n DESC LIMIT 10", (since,))]
                    agents = [{"agente": a, "usos": n} for a, n in c.execute(
                        "SELECT agent, count(*) FROM reads WHERE ts>=? GROUP BY agent ORDER BY 2 DESC",
                        (since,))]
                    last = c.execute("SELECT max(ts) FROM reads").fetchone()[0]
                return self._send(200, {"dias": days, "aperturas_notas": opens, "preguntas_ask": asks,
                                        "por_dia": by_day, "top_notas": top, "por_agente": agents,
                                        "ultima_lectura": last})
            if u.path == "/api/stats":
                with db() as c:
                    n = c.execute("SELECT count(*) FROM notes").fetchone()[0]
                    e = c.execute("SELECT count(*) FROM links").fetchone()[0]
                try:
                    with db() as c:
                        embs = c.execute("SELECT COUNT(*) n FROM emb").fetchone()["n"]
                except sqlite3.Error:
                    embs = 0
                return self._send(200, {"notas": n, "enlaces": e, "embeddings": embs, "vaults": [str(v) for v in VAULTS]})
            if u.path == "/api/scan":
                return self._send(200, scan(False))
            return self._send(404, {"error": "ruta desconocida"})
        except Exception as e:
            log(f"GET {u.path}: {e}")
            return self._send(500, {"error": str(e)})

    def do_POST(self):
        u = urlparse(self.path)
        try:
            if not self._guard():
                return
            n = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(n) or b"{}")
            if u.path == "/api/save":
                return self._send(200, save(body["path"], body.get("content", ""), force=bool(body.get("force"))))
            if u.path == "/api/capture":
                return self._send(200, capture(body.get("text", ""), body.get("title"),
                                               body.get("tags"), body.get("source", "telegram"),
                                               body.get("tipo", "captura")))
            if u.path == "/api/delete":
                return self._send(200, delete(body["path"], force=bool(body.get("force"))))
            if u.path == "/api/rename":
                return self._send(200, rename(body["path"], body.get("name", ""), force=bool(body.get("force"))))
            if u.path == "/api/restore":
                return self._send(200, restore(body["path"], body.get("hash", "")))
            if u.path == "/api/autolink":
                if body.get("all"):
                    return self._send(200, autolink_all())
                return self._send(200, autolink(body["path"]))
            if u.path == "/api/scan":
                return self._send(200, scan(False))
            return self._send(404, {"error": "ruta desconocida"})
        except Exception as e:
            log(f"POST {u.path}: {e}")
            return self._send(400, {"error": str(e)})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8808)
    ap.add_argument("--scan-only", action="store_true")
    ap.add_argument("--show-token", action="store_true")
    a = ap.parse_args()
    init_db()
    if a.show_token:
        print(get_token())
        return
    if a.scan_only:
        print(scan(False))
        return
    print("scan inicial:", scan(False))
    for v in VAULTS:
        if v.exists():
            git_init(v)
    threading.Thread(target=watcher, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    log(f"cerebro arriba en :{a.port}")
    print(f"Cerebro en http://127.0.0.1:{a.port} · vaults: {[str(v) for v in VAULTS]}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
