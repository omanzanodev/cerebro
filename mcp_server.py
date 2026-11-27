#!/usr/bin/env python3
"""Servidor MCP (stdio) para Cerebro — JSON-RPC 2.0, stdlib puro.
Herramientas: buscar, leer, guardar, capturar, preguntar, recientes, tags, historial.
Registra en Claude Desktop/Claude Code/Hermes como: python3 ~/cerebro/mcp_server.py
El token se lee de ~/.cerebro/token (o CEREBRO_TOKEN/CEREBRO_URL para remoto por túnel SSH).
"""
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

API = os.environ.get("CEREBRO_URL", "http://127.0.0.1:8808")
TOKEN = os.environ.get("CEREBRO_TOKEN") or (Path.home() / ".cerebro/token").read_text().strip()

TOOLS = [
    {"name": "buscar", "description": "Busca en el cerebro de Óscar (búsqueda híbrida: FTS + semántica). Devuelve título, ruta, extracto y puntuación.",
     "inputSchema": {"type": "object", "properties": {
         "q": {"type": "string", "description": "Consulta en lenguaje natural o palabras clave"},
         "tag": {"type": "string", "description": "Filtrar por etiqueta"},
         "folder": {"type": "string", "description": "Filtrar por carpeta (inbox, concepts…)"}},
         "required": ["q"]}},
    {"name": "leer", "description": "Lee una nota completa del cerebro por su ruta.",
     "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}},
    {"name": "capturar", "description": "Guarda texto nuevo en el cerebro (inbox, captura literal). Úsalo cuando Óscar diga 'guarda esto'. NO resumas: texto literal.",
     "inputSchema": {"type": "object", "properties": {
         "text": {"type": "string"}, "title": {"type": "string"},
         "tags": {"type": "array", "items": {"type": "string"}},
         "tipo": {"type": "string", "description": "captura|verificacion|concepto|audio"}},
         "required": ["text"]}},
    {"name": "guardar", "description": "Sobrescribe una nota existente con contenido markdown completo. Lee antes con 'leer' si solo cambias una parte.",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]}},
    {"name": "preguntar", "description": "Pregunta al cerebro: recupera notas relevantes y sintetiza respuesta con fuentes citadas.",
     "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]}},
    {"name": "recientes", "description": "Las notas modificadas más recientemente.",
     "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer"}}}},
    {"name": "tags", "description": "Lista de etiquetas del vault.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "historial", "description": "Commits git de una nota (historial de versiones).",
     "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}},
]


def api(method, path, body=None):
    req = urllib.request.Request(API + path, method=method,
                                 data=json.dumps(body, ensure_ascii=False).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", "X-Token": TOKEN})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def call_tool(name, args):
    if name == "buscar":
        return api("GET", "/api/search?q=" + urllib.parse.quote(args["q"], safe="")
                   + (f"&tag={args['tag']}" if args.get("tag") else "")
                   + (f"&folder={args['folder']}" if args.get("folder") else ""))
    if name == "leer":
        return api("GET", "/api/note?path=" + urllib.parse.quote(args["path"], safe=""))
    if name == "capturar":
        return api("POST", "/api/capture", {"text": args["text"], "title": args.get("title"),
                                            "tags": args.get("tags", []), "source": "mcp",
                                            "tipo": args.get("tipo", "captura")})
    if name == "guardar":
        return api("POST", "/api/save", {"path": args["path"], "content": args["content"]})
    if name == "preguntar":
        return api("GET", "/api/ask?q=" + urllib.parse.quote(args["q"], safe=""))
    if name == "recientes":
        return api("GET", f"/api/recent?limit={args.get('limit', 10)}")
    if name == "tags":
        return api("GET", "/api/tags")
    if name == "historial":
        return api("GET", "/api/history?path=" + urllib.parse.quote(args["path"], safe=""))
    raise ValueError(f"herramienta desconocida: {name}")


def respond(id_, result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": id_}
    if error:
        msg["error"] = error
    else:
        msg["result"] = result
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        id_ = req.get("id")
        method = req.get("method", "")
        params = req.get("params") or {}
        try:
            if method == "initialize":
                respond(id_, {"protocolVersion": params.get("protocolVersion", "2024-11-05"),
                              "capabilities": {"tools": {}},
                              "serverInfo": {"name": "cerebro", "version": "1.0.0"}})
            elif method == "ping":
                respond(id_, {})
            elif method == "tools/list":
                respond(id_, {"tools": TOOLS})
            elif method == "tools/call":
                out = call_tool(params["name"], params.get("arguments") or {})
                text = json.dumps(out, ensure_ascii=False)[:24000]
                respond(id_, {"content": [{"type": "text", "text": text}]})
            elif method.startswith("notifications/"):
                pass  # sin respuesta
            else:
                if id_ is not None:
                    respond(id_, error={"code": -32601, "message": f"método desconocido: {method}"})
        except Exception as e:
            if id_ is not None:
                respond(id_, error={"code": -32000, "message": str(e)[:300]})


if __name__ == "__main__":
    main()
