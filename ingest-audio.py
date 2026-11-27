#!/usr/bin/env python3
"""Transcribe notas de voz nuevas y las guarda en Cerebro.

Uso: python3 ingest-audio.py [--once] [--min-age 30]
Escanea ~/.hermes/cache (audio y adjuntos), evita duplicados por hash.
"""
import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HOME = Path.home()
STATE = HOME / ".cerebro" / "ingest-audio.json"
DIRS = [HOME / ".hermes" / "cache" / "audio", HOME / ".hermes" / "cache" / "documents" / "native-inputs"]
EXTS = {".ogg", ".mp3", ".m4a", ".wav", ".opus", ".webm", ".flac"}
API = "http://127.0.0.1:8808/api/capture"


def token():
    return (HOME / ".cerebro" / "token").read_text().strip()


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def transcribe(p, outdir):
    wav = outdir / "a.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(p), "-ar", "16000", "-ac", "1", str(wav)],
                   check=True, timeout=120)
    subprocess.run(["whisper", str(wav), "--model", "small", "--language", "es",
                    "--output_format", "txt", "--output_dir", str(outdir), "--fp16", "False"],
                   check=True, timeout=600, capture_output=True)
    txt = outdir / "a.txt"
    return txt.read_text(encoding="utf-8").strip() if txt.exists() else ""


def save(text, title):
    body = json.dumps({"text": text, "title": title[:80], "tags": ["voz", "transcripcion"],
                       "source": "audio", "tipo": "audio"}, ensure_ascii=False).encode()
    req = urllib.request.Request(API, data=body, headers={"Content-Type": "application/json",
                                                          "X-Token": token()})
    return json.loads(urllib.request.urlopen(req, timeout=20).read().decode())


def candidates(min_age):
    out = []
    now = time.time()
    for d in DIRS:
        if not d.exists():
            continue
        for p in d.rglob("*"):
            if p.is_file() and p.suffix.lower() in EXTS:
                try:
                    if now - p.stat().st_mtime < min_age:
                        continue
                except OSError:
                    continue
                out.append(p)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--min-age", type=int, default=20)
    a = ap.parse_args()
    STATE.parent.mkdir(parents=True, exist_ok=True)
    done = json.loads(STATE.read_text()) if STATE.exists() else {}
    n = 0
    for p in candidates(a.min_age):
        h = sha(p)
        if h in done:
            continue
        try:
            with tempfile.TemporaryDirectory() as td:
                txt = transcribe(p, Path(td))
            if len(txt) < 10:
                done[h] = {"skip": True, "file": str(p)}
                continue
            first = txt.split(".")[0][:70].strip() or "Nota de voz"
            r = save(txt, first)
            done[h] = {"path": r.get("path"), "file": str(p), "ts": time.time()}
            n += 1
            print(f"OK {first} -> {Path(r.get('path','')).name}")
        except Exception as e:
            print(f"ERR {p.name}: {e}", file=sys.stderr)
        STATE.write_text(json.dumps(done, ensure_ascii=False, indent=1))
    if n:
        print(f"nuevas notas de voz: {n}")


if __name__ == "__main__":
    main()
