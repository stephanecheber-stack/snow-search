# snow-search : recherche dans la doc ServiceNow

Le script `snq.py` est en Python, sans dépendance externe (Python 3.9 ou plus récent, avec SQLite FTS5, inclus par défaut sous Windows).

## Installation (une seule fois, dans PowerShell)

```powershell
# 1. Ranger le script
mkdir C:\ANTIGRAVITY_PROJECT\snow-search
# copier snq.py dans ce dossier

# 2. Mettre de côté la copie incomplète (21 % de fichiers vides)
Rename-Item C:\ANTIGRAVITY_PROJECT\ServicenowDocs ServicenowDocs_old

# 3. Cloner la doc officielle, version Australia, uniquement le Markdown
cd C:\ANTIGRAVITY_PROJECT
git clone --depth 1 --branch australia --filter=blob:none --sparse https://github.com/ServiceNow/ServiceNowDocs.git ServicenowDocs
cd ServicenowDocs
git sparse-checkout set markdown

# 4. Construire l'index (quelques minutes)
cd C:\ANTIGRAVITY_PROJECT\snow-search
python snq.py build
```

Le build annonce une quinzaine de fichiers vides : ils sont vides aussi sur GitHub, c'est normal. Au-delà de 100, la copie est incomplète. Une fois que c'est vérifié, `ServicenowDocs_old` peut être supprimé.

## Utilisation

```powershell
python snq.py search change advisory board
python snq.py search "risk assessment" --bundle it-service-management --type task -n 5
python snq.py show it-service-management/configure-risk-change-mgmt.md --toc
python snq.py show it-service-management/configure-risk-change-mgmt.md --section "Risk conditions"
python snq.py status
```

- `search` : 10 résultats classés (titre, chemin, description, date, et la section la plus pertinente quand ce n'est pas le début de la page). Tous les mots sont exigés ; s'il n'y a aucun résultat, la recherche se relance avec au moins un mot. `--raw` accepte la syntaxe FTS5 (`"phrase exacte"`, `OR`, `NEAR`).
- `show` : texte nettoyé (tableaux aplatis, liens raccourcis), tronqué à 15 000 caractères sauf avec `--full`. `--toc` liste les sections, `--section` n'en affiche qu'une.
- Chaque sortie commence par `[doc ServiceNow · release … · index du … · commit …]`. Si la doc a changé depuis l'index, un avertissement demande de relancer `build`.

## Brancher Claude (serveur MCP)

`snq_mcp.py` expose `snq.py` à Claude comme outils natifs (`snow_search`, `snow_show`, `snow_status`, lecture seule). Le copier dans `C:\ANTIGRAVITY_PROJECT\snow-search\`, à côté de `snq.py`. Aucune installation : bibliothèque standard uniquement.

**Claude Desktop** : Paramètres > Développeur > Modifier la config, puis ajouter dans `claude_desktop_config.json` (fusionner avec un bloc `mcpServers` existant), et redémarrer Claude Desktop :

```json
{
  "mcpServers": {
    "snow-docs": {
      "command": "python",
      "args": ["C:\\ANTIGRAVITY_PROJECT\\snow-search\\snq_mcp.py"]
    }
  }
}
```

**Claude Code** (une fois, disponible dans tous les projets) :

```powershell
claude mcp add snow-docs -s user -- python C:\ANTIGRAVITY_PROJECT\snow-search\snq_mcp.py
claude mcp list    # doit afficher : snow-docs ... Connected
```

Si `python` n'est pas trouvé, mettre le chemin complet (résultat de `where python`). Le build reste en ligne de commande (`python snq.py build`), jamais via Claude.

## Changer de version plus tard

```powershell
cd C:\ANTIGRAVITY_PROJECT\ServicenowDocs
git fetch --depth 1 origin <nouvelle-branche>
git checkout <nouvelle-branche>
cd ..\snow-search
python snq.py build
```

## Variables (facultatives)

- `SNOW_DOCS` : dossier de la doc (par défaut `C:\ANTIGRAVITY_PROJECT\ServicenowDocs`)
- `SNOW_INDEX` : fichier d'index (par défaut `snow_index.db` à côté du script)

## Tests

```powershell
cd C:\ANTIGRAVITY_PROJECT\snow-search
python -m unittest discover -s tests -v
```

Les tests utilisent les fausses pages de `tests/fixtures/`, copiées dans un dossier temporaire, et un index temporaire (via `SNOW_DOCS` et `SNOW_INDEX`) : ils ne touchent jamais à la vraie doc ni à `snow_index.db`. Ils couvrent `build`, `search` (classement, filtres, `--raw`, relance avec au moins un mot), `show` (`--toc`, `--section`, troncature), `status` (doc modifiée depuis l'index) et le serveur MCP. GitHub les lance à chaque push et pull request (Windows et Linux, Python 3.9 et 3.13), voir `.github/workflows/tests.yml`.
