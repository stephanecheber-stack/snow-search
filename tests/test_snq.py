"""Tests de snq.py et snq_mcp.py (bibliothèque standard uniquement).

Lancer depuis la racine du dépôt :  python -m unittest discover -s tests -v

Les tests ne touchent jamais à la vraie doc ni au vrai index : les pages de
tests/fixtures/ sont copiées dans un dossier temporaire (transformé en dépôt git),
et SNOW_DOCS / SNOW_INDEX pointent vers ce dossier et un index temporaire.
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
FIXTURES = os.path.join(HERE, "fixtures")
SNQ = os.path.join(REPO, "snq.py")
SNQ_MCP = os.path.join(REPO, "snq_mcp.py")
HAS_GIT = shutil.which("git") is not None

sys.path.insert(0, REPO)
import snq  # noqa: E402


def _force_remove(func, path, _exc):
    """Windows : les objets git sont en lecture seule, rmtree échoue sans ça."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


def git(cwd, *args):
    subprocess.run(
        ["git", "-c", "user.name=tests", "-c", "user.email=tests@example.invalid",
         "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", *args],
        cwd=cwd, check=True, capture_output=True)


class SnqCase(unittest.TestCase):
    """Copie les fixtures dans un dossier temporaire et construit un index une fois."""

    use_git = True

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="snq-tests-")
        cls.docs = os.path.join(cls.tmp, "ServicenowDocs")
        shutil.copytree(FIXTURES, os.path.join(cls.docs, "markdown"))
        cls.prepare_docs()
        if cls.use_git and HAS_GIT:
            git(cls.docs, "init", "-q")
            git(cls.docs, "add", "-A")
            git(cls.docs, "commit", "-q", "-m", "doc de test")
        cls.db = os.path.join(cls.tmp, "index", "snow_index.db")
        os.makedirs(os.path.dirname(cls.db))
        cls.build_output = cls.snq("build").stdout

    @classmethod
    def prepare_docs(cls):
        """Point d'extension : ajoute des fichiers avant le build."""

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, onerror=_force_remove)

    @classmethod
    def env(cls):
        env = dict(os.environ, SNOW_DOCS=cls.docs, SNOW_INDEX=cls.db, PYTHONIOENCODING="utf-8")
        env.pop("PYTHONPATH", None)
        return env

    @classmethod
    def snq(cls, *args, check=True):
        r = subprocess.run([sys.executable, SNQ, *args], env=cls.env(), capture_output=True,
                           encoding="utf-8", timeout=120)
        if check and r.returncode != 0:
            raise AssertionError(f"snq.py {' '.join(args)} a échoué ({r.returncode}) :\n"
                                 f"{r.stdout}\n{r.stderr}")
        return r

    def result_paths(self, output):
        """Chemins des résultats d'un search, dans l'ordre."""
        lines = output.splitlines()
        return [lines[i + 1].strip() for i, line in enumerate(lines)
                if line[:1].isdigit() and ". " in line and i + 1 < len(lines)]


# ---------------------------------------------------------------- build

class BuildTests(SnqCase):

    def test_build_compte_pages_et_fichiers_vides(self):
        # 5 pages .md non vides (index.md exclu), 1 fichier vide
        self.assertIn("Index construit : 5 pages, 1 fichiers vides ignorés", self.build_output)
        self.assertNotIn("ATTENTION", self.build_output)
        self.assertTrue(os.path.isfile(self.db))
        self.assertFalse(os.path.exists(self.db + ".tmp"))

    def test_meta_release_et_commit(self):
        con = snq.connect(self.db)
        try:
            m = snq.meta_get(con)
            paths = {p for (p,) in con.execute("SELECT path FROM docs")}
        finally:
            con.close()
        self.assertEqual(m["release"], "australia")
        self.assertEqual(m["count"], "5")
        self.assertEqual(m["empty"], "1")
        if HAS_GIT:
            self.assertRegex(m["commit"], r"^[0-9a-f]{40}$")
        self.assertIn("it-service-management/change-advisory-board.md", paths)
        self.assertNotIn("it-service-management/index.md", paths)
        self.assertNotIn("it-service-management/empty-page.md", paths)

    def test_rebuild_remplace_l_index(self):
        out = self.snq("build").stdout
        self.assertIn("5 pages", out)


class BuildManyEmptyTests(SnqCase):
    """Au-delà de EMPTY_ALERT fichiers vides, build et l'en-tête préviennent."""

    use_git = False

    @classmethod
    def prepare_docs(cls):
        folder = os.path.join(cls.docs, "markdown", "vides")
        os.makedirs(folder)
        for i in range(snq.EMPTY_ALERT + 1):
            open(os.path.join(folder, f"vide-{i:03d}.md"), "w").close()

    def test_alerte_fichiers_vides(self):
        self.assertIn(f"{snq.EMPTY_ALERT + 2} fichiers vides ignorés", self.build_output)
        self.assertIn("ATTENTION : beaucoup de fichiers vides", self.build_output)
        status = self.snq("status").stdout
        self.assertIn(f"ATTENTION : {snq.EMPTY_ALERT + 2} fichiers vides", status)


class BuildErrorTests(unittest.TestCase):

    def test_dossier_doc_introuvable(self):
        tmp = tempfile.mkdtemp(prefix="snq-tests-")
        try:
            env = dict(os.environ, SNOW_DOCS=os.path.join(tmp, "absent"),
                       SNOW_INDEX=os.path.join(tmp, "x.db"), PYTHONIOENCODING="utf-8")
            r = subprocess.run([sys.executable, SNQ, "build"], env=env, capture_output=True,
                               encoding="utf-8", timeout=60)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("Dossier de doc introuvable", r.stderr)
        finally:
            shutil.rmtree(tmp, onerror=_force_remove)

    def test_index_absent(self):
        tmp = tempfile.mkdtemp(prefix="snq-tests-")
        try:
            env = dict(os.environ, SNOW_DOCS=tmp, SNOW_INDEX=os.path.join(tmp, "absent.db"),
                       PYTHONIOENCODING="utf-8")
            r = subprocess.run([sys.executable, SNQ, "search", "change"], env=env,
                               capture_output=True, encoding="utf-8", timeout=60)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("Index introuvable", r.stderr)
        finally:
            shutil.rmtree(tmp, onerror=_force_remove)


# ---------------------------------------------------------------- search

class SearchTests(SnqCase):

    def test_en_tete(self):
        first = self.snq("search", "change").stdout.splitlines()[0]
        self.assertTrue(first.startswith("[doc ServiceNow · release australia · index du "), first)
        self.assertIn("· 5 pages]", first)

    def test_meilleure_page_en_premier(self):
        out = self.snq("search", "change", "advisory", "board").stdout
        paths = self.result_paths(out)
        self.assertEqual(paths[0], "it-service-management/change-advisory-board.md")
        self.assertIn("Configure the change advisory board [task, 2026-10-01]", out)
        # tous les mots sont exigés : import-sets ne contient pas "board"
        self.assertNotIn("platform-administration/import-sets.md", paths)

    def test_titre_prioritaire(self):
        paths = self.result_paths(self.snq("search", "risk").stdout)
        self.assertEqual(paths[0], "it-service-management/risk-assessment.md")

    def test_section_la_plus_pertinente(self):
        out = self.snq("search", "machine", "learning").stdout
        self.assertIn('section : "Risk intelligence"', out)

    def test_variante_cf_fusionnee(self):
        paths = self.result_paths(self.snq("search", "risk", "conditions").stdout)
        self.assertIn("it-service-management/risk-assessment.md", paths)
        self.assertNotIn("it-service-management/risk-assessment-cf.md", paths)
        self.assertEqual(len(paths), len(set(paths)))

    def test_filtre_bundle(self):
        paths = self.result_paths(self.snq("search", "table", "--bundle", "api").stdout)
        self.assertEqual(paths, ["api-reference/glide-record-api.md"])
        out = self.snq("search", "table", "--bundle", "platform-administration").stdout
        self.assertEqual(self.result_paths(out), ["platform-administration/import-sets.md"])

    def test_filtre_type(self):
        out = self.snq("search", "change", "--type", "task").stdout
        self.assertEqual(self.result_paths(out),
                         ["it-service-management/change-advisory-board.md"])
        out = self.snq("search", "change", "--type", "reference").stdout
        self.assertIn("Aucun résultat.", out)

    def test_limite_n(self):
        out = self.snq("search", "the", "-n", "2").stdout
        self.assertIn("2 résultats :", out)
        self.assertEqual(len(self.result_paths(out)), 2)

    def test_raw_phrase_exacte(self):
        out = self.snq("search", "--raw", '"transform map"').stdout
        self.assertEqual(self.result_paths(out), ["platform-administration/import-sets.md"])
        # sans --raw les mots sont cherchés séparément, dans n'importe quel ordre
        out = self.snq("search", "--raw", '"map transform"').stdout
        self.assertIn("Aucun résultat.", out)

    def test_raw_or(self):
        out = self.snq("search", "--raw", "GlideRecord OR transform").stdout
        self.assertEqual(sorted(self.result_paths(out)),
                         ["api-reference/glide-record-api.md",
                          "platform-administration/import-sets.md"])

    def test_raw_pas_de_relance(self):
        out = self.snq("search", "--raw", "advisory zzzintrouvable").stdout
        self.assertIn("Aucun résultat.", out)

    def test_relance_avec_au_moins_un_mot(self):
        out = self.snq("search", "advisory", "zzzintrouvable").stdout
        self.assertIn("(aucun résultat avec tous les mots : résultats avec au moins un mot)", out)
        self.assertIn("it-service-management/change-advisory-board.md", self.result_paths(out))

    def test_aucun_resultat(self):
        out = self.snq("search", "zzzintrouvable").stdout
        self.assertIn("Aucun résultat.", out)

    def test_index_md_jamais_indexe(self):
        paths = self.result_paths(self.snq("search", "zanzibarquux").stdout)
        self.assertEqual(paths, ["it-service-management/risk-assessment.md"])

    def test_racines_porter_et_accents(self):
        # "approvals" retrouve "approve"/"approval" ; les accents sont ignorés
        self.assertIn("it-service-management/change-advisory-board.md",
                      self.result_paths(self.snq("search", "approvals").stdout))
        self.assertIn("api-reference/glide-record-api.md",
                      self.result_paths(self.snq("search", "glíderecord").stdout))

    def test_requete_vide(self):
        r = self.snq("search", "!!!", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Requête vide", r.stderr)


# ---------------------------------------------------------------- show

class ShowTests(SnqCase):

    @classmethod
    def prepare_docs(cls):
        big = ["---", 'title: "Very long page"', 'release: "australia"',
               'last_updated: "2026-01-01"', "---", "", "# Very long page", ""]
        for i in range(40):
            big += [f"## Part {i}", "", "Lorem ipsum dolor sit amet. " * 20, ""]
        with open(os.path.join(cls.docs, "markdown", "api-reference", "long-page.md"), "w",
                  encoding="utf-8", newline="\n") as f:
            f.write("\n".join(big))

    def test_en_tete_page(self):
        out = self.snq("show", "it-service-management/change-advisory-board.md").stdout
        lines = out.splitlines()
        self.assertEqual(lines[0], "[Configure the change advisory board · release australia"
                                   " · maj 2026-10-01]")
        self.assertEqual(lines[1], "[source : https://www.servicenow.com/docs/r/australia/"
                                   "it-service-management/change-advisory-board.html]")

    def test_nettoyage(self):
        out = self.snq("show", "it-service-management/risk-assessment.md").stdout
        self.assertIn("| High | 1 |", out)            # tableau HTML aplati
        self.assertIn("| Low & minor | 3 |", out)      # entités HTML décodées
        self.assertNotIn("<td>", out)
        self.assertIn("(it-service-management/change-advisory-board.md)", out)  # lien raccourci
        self.assertNotIn("raw.githubusercontent.com", out)
        out = self.snq("show", "it-service-management/change-advisory-board.md").stdout
        self.assertIn("change_manager", out)           # échappements Markdown retirés

    def test_chemin_windows(self):
        out = self.snq("show", "\\it-service-management\\change-advisory-board.md").stdout
        self.assertIn("Configure the change advisory board", out)

    def test_toc(self):
        out = self.snq("show", "api-reference/glide-record-api.md", "--toc").stdout
        toc = out.splitlines()[2:]
        self.assertEqual(toc, [
            "- GlideRecord API",
            "  - GlideRecord - addQuery(String name, Object value)",
            "    - Parameters",
            "    - Example",
            "  - GlideRecord - insert()",
            "  - GlideRecord - deleteRecord()",
        ])

    def test_section_au_milieu(self):
        out = self.snq("show", "api-reference/glide-record-api.md", "--section", "addquery").stdout
        self.assertIn("## GlideRecord - addQuery", out)
        self.assertIn("### Parameters", out)          # sous-sections incluses
        self.assertIn("gr.addQuery('active', true);", out)
        self.assertNotIn("insert()", out)             # s'arrête à la section suivante
        self.assertNotIn("GlideRecord is used to query", out)

    def test_derniere_section(self):
        out = self.snq("show", "api-reference/glide-record-api.md", "--section",
                       "deleteRecord").stdout
        self.assertIn("Deletes the current record.", out)
        self.assertNotIn("insert()", out)

    def test_section_introuvable(self):
        r = self.snq("show", "api-reference/glide-record-api.md", "--section", "zzz", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Section introuvable : zzz", r.stderr)

    def test_fichier_introuvable(self):
        r = self.snq("show", "api-reference/absent.md", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Fichier introuvable", r.stderr)

    def test_troncature(self):
        out = self.snq("show", "api-reference/long-page.md").stdout
        self.assertIn(f"[... tronqué à {snq.SHOW_MAX_CHARS} caractères sur", out)
        body = out.split("\n", 2)[2]
        self.assertLess(len(body), snq.SHOW_MAX_CHARS + 200)

    def test_full_sans_troncature(self):
        out = self.snq("show", "api-reference/long-page.md", "--full").stdout
        self.assertNotIn("tronqué", out)
        self.assertGreater(len(out), snq.SHOW_MAX_CHARS)
        self.assertIn("## Part 39", out)

    def test_page_courte_non_tronquee(self):
        out = self.snq("show", "platform-administration/import-sets.md").stdout
        self.assertNotIn("tronqué", out)


# ---------------------------------------------------------------- status

class StatusTests(SnqCase):

    def test_status(self):
        out = self.snq("status").stdout
        self.assertIn("release australia", out)
        self.assertIn(f"doc : {os.path.join(self.docs, 'markdown')}", out)
        self.assertRegex(out, r"\n\s+3\s+it-service-management")
        self.assertRegex(out, r"\n\s+1\s+api-reference")
        self.assertRegex(out, r"\n\s+1\s+platform-administration")
        self.assertNotIn("ATTENTION", out)

    @unittest.skipUnless(HAS_GIT, "git absent")
    def test_commit_dans_en_tete(self):
        commit = subprocess.run(["git", "-C", self.docs, "rev-parse", "HEAD"],
                                capture_output=True, text=True).stdout.strip()
        self.assertIn(f"· commit {commit[:7]} ·", self.snq("status").stdout)

    @unittest.skipUnless(HAS_GIT, "git absent")
    def test_doc_modifiee_depuis_l_index(self):
        page = os.path.join(self.docs, "markdown", "platform-administration", "import-sets.md")
        with open(page, "a", encoding="utf-8") as f:
            f.write("\nNouvelle ligne.\n")
        git(self.docs, "commit", "-q", "-am", "doc modifiée")
        try:
            for cmd in (("status",), ("search", "import")):
                self.assertIn("ATTENTION : la doc a changé depuis l'index", self.snq(*cmd).stdout)
        finally:
            self.snq("build")
        self.assertNotIn("ATTENTION", self.snq("status").stdout)


class StatusSansGitTests(SnqCase):
    """Doc hors dépôt git : pas de commit, pas de fausse alerte."""

    use_git = False

    def test_commit_inconnu(self):
        out = self.snq("status").stdout
        self.assertIn("· commit inconnu ·", out)
        self.assertNotIn("ATTENTION", out)


# ---------------------------------------------------------------- serveur MCP

class McpTests(SnqCase):

    def mcp(self, *messages):
        data = "".join(json.dumps(m) + "\n" for m in messages)
        r = subprocess.run([sys.executable, SNQ_MCP], input=data.encode("utf-8"), env=self.env(),
                           capture_output=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))
        replies = [json.loads(line) for line in r.stdout.decode("utf-8").splitlines() if line]
        return {rep["id"]: rep for rep in replies}

    def call(self, name, **arguments):
        rep = self.mcp({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                        "params": {"name": name, "arguments": arguments}})[1]
        result = rep["result"]
        return result["content"][0]["text"], result["isError"]

    def test_initialize_et_liste_des_outils(self):
        replies = self.mcp(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                        "clientInfo": {"name": "tests", "version": "0"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "ping"},
        )
        self.assertEqual(sorted(replies), [1, 2, 3])  # pas de réponse à la notification
        init = replies[1]["result"]
        self.assertEqual(init["protocolVersion"], "2025-06-18")
        self.assertEqual(init["serverInfo"]["name"], "snow-docs")
        tools = replies[2]["result"]["tools"]
        self.assertEqual(sorted(t["name"] for t in tools),
                         ["snow_search", "snow_show", "snow_status"])
        for tool in tools:
            self.assertIs(tool["annotations"]["readOnlyHint"], True, tool["name"])
            self.assertNotIn("build", json.dumps(tool["inputSchema"]))
        self.assertEqual(replies[3]["result"], {})

    def test_version_de_protocole_inconnue(self):
        rep = self.mcp({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                        "params": {"protocolVersion": "1999-01-01"}})[1]
        self.assertEqual(rep["result"]["protocolVersion"], "2025-06-18")

    def test_snow_search(self):
        text, error = self.call("snow_search", query="change advisory board", limit=3)
        self.assertFalse(error)
        self.assertIn("release australia", text)
        self.assertEqual(self.result_paths(text)[0],
                         "it-service-management/change-advisory-board.md")

    def test_snow_search_filtres_et_raw(self):
        text, _ = self.call("snow_search", query="table", bundle="api", type="reference")
        self.assertEqual(self.result_paths(text), ["api-reference/glide-record-api.md"])
        text, _ = self.call("snow_search", query='"transform map"', raw=True)
        self.assertEqual(self.result_paths(text), ["platform-administration/import-sets.md"])

    def test_snow_show(self):
        text, error = self.call("snow_show", path="api-reference/glide-record-api.md",
                                section="insert")
        self.assertFalse(error)
        self.assertIn("Returns the sys_id.", text)
        text, _ = self.call("snow_show", path="api-reference/glide-record-api.md", toc=True)
        self.assertIn("  - GlideRecord - insert()", text)

    def test_snow_status(self):
        text, error = self.call("snow_status")
        self.assertFalse(error)
        self.assertIn("it-service-management", text)

    def test_erreur_renvoyee_sans_planter(self):
        text, error = self.call("snow_show", path="absent.md")
        self.assertTrue(error)
        self.assertIn("Fichier introuvable", text)

    def test_pas_d_outil_build(self):
        rep = self.mcp({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                        "params": {"name": "snow_build", "arguments": {}}})[1]
        self.assertEqual(rep["error"]["code"], -32602)

    def test_methode_inconnue_et_ligne_invalide(self):
        data = "pas du json\n" + json.dumps({"jsonrpc": "2.0", "id": 7, "method": "nope"}) + "\n"
        r = subprocess.run([sys.executable, SNQ_MCP], input=data.encode("utf-8"), env=self.env(),
                           capture_output=True, timeout=60)
        rep = json.loads(r.stdout.decode("utf-8"))
        self.assertEqual(rep["id"], 7)
        self.assertEqual(rep["error"]["code"], -32601)

    def test_le_serveur_ne_modifie_pas_l_index(self):
        before = os.path.getmtime(self.db), os.path.getsize(self.db)
        self.call("snow_search", query="risk")
        self.call("snow_status")
        self.assertEqual((os.path.getmtime(self.db), os.path.getsize(self.db)), before)


if __name__ == "__main__":
    unittest.main()
