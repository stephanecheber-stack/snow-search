#!/usr/bin/env python3
"""snq.py - recherche dans la documentation ServiceNow (Markdown) via un index SQLite FTS5.

Commandes :
    python snq.py build                      reconstruit tout l'index
    python snq.py search "mots clés" [--bundle B] [--type task|concept|reference] [-n 10]
    python snq.py show <chemin> [--toc] [--section "Titre"] [--full]
    python snq.py status                     version, date et état de l'index

Bibliothèque standard uniquement. La doc n'est jamais modifiée : l'index est un
fichier séparé (snow_index.db, à côté de ce script), reconstructible à tout moment.
"""
import argparse
import datetime
import html
import os
import re
import sqlite3
import subprocess
import sys

DOCS_DEFAULT = os.environ.get("SNOW_DOCS", r"C:\ANTIGRAVITY_PROJECT\ServicenowDocs")
DB_DEFAULT = os.environ.get(
    "SNOW_INDEX", os.path.join(os.path.dirname(os.path.abspath(__file__)), "snow_index.db")
)
SHOW_MAX_CHARS = 15000
# Le dépôt officiel contient lui-même quelques fichiers vides (17 sur la branche australia
# au 2026-11-19) : on n'alerte qu'au-delà de ce seuil.
EMPTY_ALERT = 100
HEADING = re.compile(r"^(#{1,6})\s+(.*)$")

RAW_URL = re.compile(
    r"https://raw\.githubusercontent\.com/ServiceNow/ServiceNowDocs/[^/]+/markdown/"
)


# ---------------------------------------------------------------- utilitaires

def out(text=""):
    print(text)


def markdown_root(docs):
    """Dossier qui contient les bundles (clone Git : <docs>/markdown)."""
    for cand in (os.path.join(docs, "markdown"), os.path.join(docs, "ServiceNowDocs-australia")):
        if os.path.isdir(cand):
            return cand
    return docs


def git(docs, *args):
    try:
        r = subprocess.run(["git", "-C", docs, *args], capture_output=True, text=True, timeout=10)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def split_frontmatter(text):
    """Renvoie (dict des champs, corps). En-tête YAML simple, une clé par ligne."""
    meta = {}
    if not text.startswith("---"):
        return meta, text
    end = text.find("\n---", 3)
    if end == -1:
        return meta, text
    for line in text[3:end].splitlines():
        if ":" not in line or line.startswith((" ", "\t", "-")):
            continue
        key, _, val = line.partition(":")
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        if val.startswith("[") and val.endswith("]"):
            val = " > ".join(p.strip().strip("\"'") for p in val[1:-1].split(","))
        meta[key.strip()] = re.sub(r"\\([()\[\]_*])", r"\1", val)
    body = text[end + 4:]
    return meta, body.lstrip("\n")


TABLE = re.compile(r"<table[^>]*>.*?</table>", re.S | re.I)
ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
CELL = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.S | re.I)


def flatten_table(match):
    """Tableau HTML -> une ligne par rangée, cellules séparées par ' | '."""
    rows = []
    for row in ROW.findall(match.group(0)):
        cells = [" ".join(c.split()) for c in CELL.findall(row)]
        rows.append("| " + " | ".join(cells) + " |")
    return "\n" + "\n".join(rows) + "\n"


def clean(body):
    """Texte plus court pour Claude : tableaux HTML aplatis, liens raccourcis."""
    body = RAW_URL.sub("", body)
    body = TABLE.sub(flatten_table, body)
    body = re.sub(r"<[^>\n]{1,200}>", "", body)
    body = html.unescape(body)
    body = re.sub(r"\\([()\[\]_*#<>])", r"\1", body)
    body = re.sub(r"[ \t]+\n", "\n", body)
    body = re.sub(r"\n{3,}", "\n\n", body)
    return body.strip()


def read_text(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def connect(db):
    if not os.path.exists(db):
        sys.exit(f"Index introuvable : {db}\nLance d'abord : python snq.py build")
    return sqlite3.connect(f"file:{db}?mode=ro", uri=True)


def meta_get(con):
    return dict(con.execute("SELECT key, value FROM meta"))


def header(con, docs):
    m = meta_get(con)
    line = (f"[doc ServiceNow · release {m.get('release', '?')} · index du {m.get('built', '?')}"
            f" · commit {m.get('commit', 'inconnu')[:7] or 'inconnu'} · {m.get('count', '?')} pages]")
    out(line)
    current = git(m.get("docs", docs), "rev-parse", "HEAD")
    if m.get("commit") and current and current != m["commit"]:
        out("ATTENTION : la doc a changé depuis l'index (commit différent). Lance : python snq.py build")
    if int(m.get("empty", "0") or 0) > EMPTY_ALERT:
        out(f"ATTENTION : {m['empty']} fichiers vides ignorés au build (copie incomplète ?)")


# ---------------------------------------------------------------- build

def split_sections(text):
    """Découpe aux titres # et ## -> [(titre, titres internes, texte)]."""
    parts, heading, lines = [], "", []
    for line in text.splitlines():
        h = HEADING.match(line)
        if h and len(h.group(1)) <= 2 and lines:
            parts.append((heading, lines))
            lines = []
        if h and len(h.group(1)) <= 2:
            heading = h.group(2)
        lines.append(line)
    parts.append((heading, lines))
    result = []
    for i, (heading, lines) in enumerate(parts):
        heads = [h.group(2) for h in map(HEADING.match, lines) if h]
        result.append(("" if i == 0 else heading, " ; ".join(heads), "\n".join(lines)))
    return result


def cmd_build(args):
    docs = os.path.abspath(args.docs)
    root = markdown_root(docs)
    if not os.path.isdir(root):
        sys.exit(f"Dossier de doc introuvable : {root}")
    tmp = args.db + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)
    con = sqlite3.connect(tmp)
    con.executescript("""
        PRAGMA journal_mode = OFF;
        PRAGMA synchronous = OFF;
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE docs (
            id INTEGER PRIMARY KEY, path TEXT UNIQUE, bundle TEXT, title TEXT,
            description TEXT, product TEXT, topic_type TEXT, breadcrumb TEXT,
            last_updated TEXT, release TEXT, canonical_url TEXT);
        CREATE TABLE sections (id INTEGER PRIMARY KEY, doc_id INTEGER, heading TEXT);
        CREATE VIRTUAL TABLE fts USING fts5(
            title, description, breadcrumb, headings, body,
            content = '', tokenize = 'porter unicode61 remove_diacritics 2');
    """)
    count = empty = 0
    releases = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for name in sorted(filenames):
            if not name.endswith(".md") or name == "index.md":
                continue
            full = os.path.join(dirpath, name)
            if os.path.getsize(full) == 0:
                empty += 1
                continue
            meta, body = split_frontmatter(read_text(full))
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            bundle = rel.split("/", 1)[0]
            title = meta.get("title") or name[:-3]
            rel_tag = meta.get("release", "")
            releases[rel_tag] = releases.get(rel_tag, 0) + 1
            count += 1
            cur = con.execute(
                "INSERT INTO docs (path, bundle, title, description, product, topic_type,"
                " breadcrumb, last_updated, release, canonical_url) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (rel, bundle, title, meta.get("description", ""), meta.get("product", ""),
                 meta.get("topic_type", ""), meta.get("breadcrumb", ""),
                 meta.get("last_updated", ""), rel_tag, meta.get("canonical_url", "")))
            doc_id = cur.lastrowid
            # Une entrée d'index par section de niveau 1-2 : les grosses pages (API)
            # restent bien classées et Claude peut ne lire que la section utile.
            for i, (heading, heads, text) in enumerate(split_sections(clean(body))):
                sec = con.execute("INSERT INTO sections (doc_id, heading) VALUES (?, ?)",
                                  (doc_id, heading)).lastrowid
                con.execute(
                    "INSERT INTO fts (rowid, title, description, breadcrumb, headings, body)"
                    " VALUES (?,?,?,?,?,?)",
                    (sec, title, meta.get("description", "") if i == 0 else "",
                     meta.get("breadcrumb", "") if i == 0 else "", heads, text))
            if count % 5000 == 0:
                out(f"  {count} pages indexées...")
    con.execute("CREATE INDEX docs_bundle ON docs(bundle)")
    con.execute("INSERT INTO fts(fts) VALUES ('optimize')")
    release = max(releases, key=releases.get) if releases else ""
    meta = {
        "docs": docs, "root": root, "release": release or git(docs, "rev-parse", "--abbrev-ref", "HEAD"),
        "commit": git(docs, "rev-parse", "HEAD"),
        "built": datetime.date.today().isoformat(), "count": str(count), "empty": str(empty),
    }
    con.executemany("INSERT INTO meta VALUES (?, ?)", meta.items())
    con.commit()
    con.close()
    os.replace(tmp, args.db)
    out(f"Index construit : {count} pages, {empty} fichiers vides ignorés -> {args.db}")
    if empty > EMPTY_ALERT:
        out("ATTENTION : beaucoup de fichiers vides, la copie de la doc semble incomplète.")


# ---------------------------------------------------------------- search

def fts_query(text, any_word=False):
    words = re.findall(r"\w+", text, flags=re.UNICODE)
    if not words:
        sys.exit("Requête vide.")
    return (" OR " if any_word else " ").join(f'"{w}"' for w in words)


def run_search(con, query, args, limit):
    sql = ["SELECT d.path, d.title, d.description, d.topic_type, d.last_updated, d.bundle,"
           " s.heading FROM fts JOIN sections s ON s.id = fts.rowid"
           " JOIN docs d ON d.id = s.doc_id WHERE fts MATCH ?"]
    params = [query]
    if args.bundle:
        sql.append("AND d.bundle LIKE ?")
        params.append(args.bundle + "%")
    if args.type:
        sql.append("AND d.topic_type = ?")
        params.append(args.type)
    sql.append("ORDER BY bm25(fts, 10.0, 5.0, 2.0, 4.0, 1.0) LIMIT ?")
    params.append(limit)
    return con.execute(" ".join(sql), params).fetchall()


def cmd_search(args):
    con = connect(args.db)
    header(con, args.docs)
    text = " ".join(args.query)
    query = text if args.raw else fts_query(text)
    rows = run_search(con, query, args, args.n * 8)
    mode = ""
    if not rows and not args.raw:
        rows = run_search(con, fts_query(text, any_word=True), args, args.n * 8)
        mode = " (aucun résultat avec tous les mots : résultats avec au moins un mot)"
    seen, kept = {}, []
    for row in rows:  # une ligne par page : variantes -cf et copies entre bundles fusionnées
        key = (row[0].rsplit("/", 1)[-1].replace("-cf.md", ".md"), row[1].lower())
        if key in seen:
            i = seen[key]
            if kept[i][0].endswith("-cf.md") and not row[0].endswith("-cf.md"):
                kept[i] = row
            continue
        seen[key] = len(kept)
        kept.append(row)
    kept = kept[:args.n]
    if not kept:
        out("Aucun résultat.")
        return
    out(f"{len(kept)} résultats{mode} :")
    for i, (path, title, desc, ttype, updated, _bundle, heading) in enumerate(kept, 1):
        desc = (desc[:180] + "...") if len(desc) > 180 else desc
        where = f'\n   section : "{heading}"' if heading else ""
        out(f"{i}. {title} [{ttype or '-'}, {updated or '?'}]\n   {path}{where}\n   {desc}")


# ---------------------------------------------------------------- show

def cmd_show(args):
    con = connect(args.db)
    m = meta_get(con)
    rel = args.path.replace("\\", "/").lstrip("/")
    full = os.path.join(m.get("root", markdown_root(args.docs)), *rel.split("/"))
    if not os.path.isfile(full):
        sys.exit(f"Fichier introuvable : {rel}")
    meta, body = split_frontmatter(read_text(full))
    body = clean(body)
    lines = body.splitlines()
    out(f"[{meta.get('title', rel)} · release {meta.get('release', '?')} · maj {meta.get('last_updated', '?')}]")
    out(f"[source : {meta.get('canonical_url', '').replace(chr(92), '')}]")
    if args.toc:
        for line in lines:
            h = HEADING.match(line)
            if h:
                out("  " * (len(h.group(1)) - 1) + "- " + h.group(2))
        return
    if args.section:
        want = args.section.lower()
        start = level = None
        for i, line in enumerate(lines):
            h = HEADING.match(line)
            if not h:
                continue
            if start is None and want in h.group(2).lower():
                start, level = i, len(h.group(1))
            elif start is not None and len(h.group(1)) <= level:
                lines = lines[start:i]
                break
        else:
            if start is None:
                sys.exit(f"Section introuvable : {args.section} (voir --toc)")
            lines = lines[start:]
        body = "\n".join(lines)
    if not args.full and len(body) > SHOW_MAX_CHARS:
        body = body[:SHOW_MAX_CHARS] + (
            f"\n\n[... tronqué à {SHOW_MAX_CHARS} caractères sur {len(body)} :"
            " utiliser --toc puis --section, ou --full]")
    out(body)


# ---------------------------------------------------------------- status

def cmd_status(args):
    con = connect(args.db)
    header(con, args.docs)
    m = meta_get(con)
    out(f"doc : {m.get('root')}\nindex : {args.db} ({os.path.getsize(args.db) // 1_000_000} Mo)")
    for bundle, n in con.execute("SELECT bundle, COUNT(*) FROM docs GROUP BY bundle ORDER BY 2 DESC"):
        out(f"  {n:6d}  {bundle}")


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    p = argparse.ArgumentParser(description="Recherche dans la doc ServiceNow (index SQLite FTS5).")
    p.add_argument("--docs", default=DOCS_DEFAULT, help="dossier de la doc (clone Git)")
    p.add_argument("--db", default=DB_DEFAULT, help="fichier d'index")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build", help="reconstruit tout l'index").set_defaults(func=cmd_build)
    s = sub.add_parser("search", help="cherche des pages")
    s.add_argument("query", nargs="+")
    s.add_argument("--bundle", help="préfixe de bundle, ex. it-service-management")
    s.add_argument("--type", choices=["task", "concept", "reference"])
    s.add_argument("-n", type=int, default=10)
    s.add_argument("--raw", action="store_true", help="syntaxe FTS5 brute (OR, NEAR, \"phrase\")")
    s.set_defaults(func=cmd_search)
    sh = sub.add_parser("show", help="affiche une page nettoyée")
    sh.add_argument("path")
    sh.add_argument("--toc", action="store_true", help="liste les titres de section")
    sh.add_argument("--section", help="n'affiche que cette section")
    sh.add_argument("--full", action="store_true", help="pas de troncature")
    sh.set_defaults(func=cmd_show)
    sub.add_parser("status", help="état de l'index").set_defaults(func=cmd_status)
    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
