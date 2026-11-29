#!/usr/bin/env python3
"""snq_mcp.py - serveur MCP (stdio) qui expose snq.py à Claude Desktop / Claude Code.

Trois outils en lecture seule : snow_search, snow_show, snow_status.
Bibliothèque standard uniquement, comme snq.py (à placer dans le même dossier).
Le build reste en ligne de commande : python snq.py build

Les outils appellent les fonctions de snq.py et renvoient leur texte : le même
noyau pourra servir plus tard derrière un autre transport (HTTP) sans changement.
"""
import argparse
import contextlib
import io
import json
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import snq  # noqa: E402

SERVER = {"name": "snow-docs", "version": "1.0.0"}
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")

TOOLS = [
    {
        "name": "snow_search",
        "description": (
            "Recherche plein texte dans la documentation officielle ServiceNow (en anglais, "
            "release indiquée en tête de résultat). Requête en mots-clés ANGLAIS (traduire la "
            "question). Renvoie jusqu'à `limit` pages : titre, chemin, section la plus pertinente. "
            "Ensuite lire la page avec snow_show."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "mots-clés en anglais, ex. 'change advisory board approval'"},
                "bundle": {"type": "string", "description": "préfixe de bundle, ex. 'it-service-management', 'api-reference'"},
                "type": {"type": "string", "enum": ["task", "concept", "reference"]},
                "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 30},
                "raw": {"type": "boolean", "default": False,
                        "description": "syntaxe FTS5 brute : \"phrase exacte\", OR, NEAR"},
            },
            "required": ["query"],
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "snow_show",
        "description": (
            "Affiche une page de la doc ServiceNow (texte nettoyé, URL source en tête). Pour une "
            "longue page : d'abord toc=true, puis section='Titre'. Tronqué à 15 000 caractères "
            "sauf full=true."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "chemin renvoyé par snow_search"},
                "toc": {"type": "boolean", "default": False},
                "section": {"type": "string"},
                "full": {"type": "boolean", "default": False},
            },
            "required": ["path"],
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "snow_status",
        "description": "État de l'index de la doc ServiceNow : release, date, commit, pages par bundle.",
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {"readOnlyHint": True},
    },
]


# ------------------------------------------------------------------ outils

def run(func, **kw):
    """Appelle une commande de snq.py et renvoie (texte, erreur?)."""
    args = argparse.Namespace(docs=snq.DOCS_DEFAULT, db=snq.DB_DEFAULT, **kw)
    buf = io.StringIO()
    error = False
    with contextlib.redirect_stdout(buf):
        try:
            func(args)
        except SystemExit as e:  # snq.py signale ses erreurs par sys.exit("message")
            if e.code not in (None, 0):
                print(e.code)
                error = True
    return buf.getvalue().strip() or "(aucune sortie)", error


def call_tool(name, a):
    if name == "snow_search":
        limit = max(1, min(int(a.get("limit", 10)), 30))
        return run(snq.cmd_search, query=[a["query"]], bundle=a.get("bundle"),
                   type=a.get("type"), n=limit, raw=bool(a.get("raw")))
    if name == "snow_show":
        return run(snq.cmd_show, path=a["path"], toc=bool(a.get("toc")),
                   section=a.get("section"), full=bool(a.get("full")))
    if name == "snow_status":
        return run(snq.cmd_status)
    raise KeyError(name)


# ------------------------------------------------------------------ protocole

def handle(msg):
    method, params = msg.get("method"), msg.get("params") or {}
    if method == "initialize":
        wanted = params.get("protocolVersion")
        return {
            "protocolVersion": wanted if wanted in PROTOCOLS else PROTOCOLS[0],
            "capabilities": {"tools": {}},
            "serverInfo": SERVER,
            "instructions": ("Documentation officielle ServiceNow, en anglais. Chercher avec "
                             "snow_search (mots-clés anglais), lire avec snow_show, citer l'URL source."),
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        try:
            text, error = call_tool(params.get("name"), params.get("arguments") or {})
        except KeyError as e:
            raise ValueError(f"outil ou paramètre manquant : {e}")
        except Exception:  # erreur inattendue : la renvoyer à Claude plutôt que planter
            text, error = traceback.format_exc(limit=3), True
        return {"content": [{"type": "text", "text": text}], "isError": error}
    raise LookupError(method)


def main():
    stdin = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8")
    stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", newline="\n")
    for line in stdin:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "id" not in msg:  # notification (ex. notifications/initialized) : pas de réponse
            continue
        reply = {"jsonrpc": "2.0", "id": msg["id"]}
        try:
            reply["result"] = handle(msg)
        except LookupError as e:
            reply["error"] = {"code": -32601, "message": f"méthode inconnue : {e}"}
        except ValueError as e:
            reply["error"] = {"code": -32602, "message": str(e)}
        stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
        stdout.flush()


if __name__ == "__main__":
    main()
