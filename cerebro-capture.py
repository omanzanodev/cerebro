#!/usr/bin/env python3
"""Guarda /tmp/diario.md en Cerebro. Uso: cerebro-capture.py [fichero] [titulo] [tipo]"""
import json
import sys
import urllib.request
from pathlib import Path

src = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/diario.md")
title = sys.argv[2] if len(sys.argv) > 2 else "Diario"
tipo = sys.argv[3] if len(sys.argv) > 3 else "diario"
text = src.read_text(encoding="utf-8")
token = Path.home().joinpath(".cerebro", "token").read_text().strip()
body = json.dumps({"text": text, "title": title, "tags": [tipo], "source": "cron", "tipo": tipo}).encode()
req = urllib.request.Request("http://127.0.0.1:8808/api/capture", data=body,
                             headers={"Content-Type": "application/json", "X-Token": token})
print(urllib.request.urlopen(req, timeout=15).read().decode())
