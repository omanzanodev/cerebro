#!/usr/bin/env python3
"""Servidor de embeddings para Cerebro (en Hugo, CPU).
Modelo: sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2 (384 dims).
Escucha SOLO en la IP de Tailscale — nunca en la IP pública.
"""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL = os.environ.get("EMB_MODEL", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
HOST = os.environ.get("EMB_HOST", "127.0.0.1")
PORT = int(os.environ.get("EMB_PORT", "8810"))

print(f"cargando {MODEL}…", flush=True)
from sentence_transformers import SentenceTransformer
model = SentenceTransformer(MODEL)
print("modelo cargado", flush=True)


class H(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/health":
            self._send(200, {"ok": True, "model": MODEL, "dim": model.get_sentence_embedding_dimension()})
        else:
            self._send(404, {"error": "ruta desconocida"})

    def do_POST(self):
        if self.path != "/embed":
            return self._send(404, {"error": "ruta desconocida"})
        try:
            n = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(n))
            texts = [str(t)[:4000] for t in data.get("texts", [])][:64]
            if not texts:
                return self._send(400, {"error": "texts vacío"})
            vecs = model.encode(texts, normalize_embeddings=True)
            self._send(200, {"embeddings": [v.tolist() for v in vecs]})
        except Exception as e:
            self._send(500, {"error": str(e)[:200]})

    def log_message(self, *a):
        pass


ThreadingHTTPServer((HOST, PORT), H).serve_forever()
