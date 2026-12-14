"""Corrections de sécurité v2.6 : réponses de l'API nettoyées, caractères d'inversion de texte,
liens externes confirmés, anciens réglages, empreinte du programme."""
import importlib.machinery, importlib.util, io, json, os, re, sys, tempfile
sys.path.insert(0, sys.argv[1])
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()
import eva_ligue_locale as E

RLO = "‮"

# 1) textes de l'API raccourcis, caractères d'inversion retirés, imbrication limitée
data = E.trim_api({"name": "A" * 100000 + RLO, "description": "d" * 30000,
                   "items": [{"participant": {"name": RLO + "Team" + "⁦x"}}], 5: "clé non texte"})
assert len(data["name"]) == E.MAX_API_TEXT and RLO not in data["name"]
assert len(data["description"]) == E.MAX_API_LONG_TEXT
assert data["items"][0]["participant"]["name"] == "Teamx" and 5 not in data
deep = cur = {}
for _ in range(100):
    cur["a"] = {}
    cur = cur["a"]
out, depth = E.trim_api(deep), 0
while isinstance(out, dict) and out.get("a") is not None:
    out, depth = out["a"], depth + 1
assert depth <= 41, depth


# chaque réponse de l'API passe par ce nettoyage
class FakeResp(io.BytesIO):
    def __init__(self, body, url):
        super().__init__(body)
        self._url = url
    def geturl(self):
        return self._url
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


class FakeOpener:
    def open(self, req, timeout=None):
        return FakeResp(json.dumps({"name": "x" * 5000 + RLO}).encode(), req.full_url)


real_opener, E._OPENER = E._OPENER, FakeOpener()
got = E._api_get_once("/tournaments/123")
E._OPENER = real_opener
assert len(got["name"]) == E.MAX_API_TEXT and RLO not in got["name"]
assert E.MAX_MATCH_DETAILS <= 150

# un nom de joueur piégé ne bloque plus le programme (regex sur 500 caractères au plus)
import time
t0 = time.time()
E.strip_player_tags([E.trim_api("(" * 200000)])
E.template_values(E.trim_api("a (" * 100000))
assert time.time() - t0 < 2, time.time() - t0

# 2) inversion de texte : retirée des noms, du wikitext, des messages et des noms de fichiers
assert E.clean("Bad" + RLO + "txt.exe") == "Badtxt.exe"
assert RLO not in E.wk("Team" + RLO + "Name") and "⁧" not in E.wk("a⁧b")
assert RLO not in E.discord_safe("x" + RLO + "y")
assert RLO not in E.safe_filename("page" + RLO + "txt.exe") and E.safe_filename("a﻿b") == "ab"

# 3) liens externes (site ou Discord de la salle) : on demande avant d'ouvrir ; nom du site en lettres simples
opened, asked = [], []
E.webbrowser.open = opened.append
answer = [False]
E.messagebox.askyesno = lambda title, msg, **k: asked.append(msg) or answer[0]
warned = []
E.messagebox.showwarning = lambda title, msg, **k: warned.append(msg)
E.open_url("https://competitive.eva.gg/fr/tournaments/1/")
E.open_url("https://liquipedia.net/eva/Main_Page")
assert len(opened) == 2 and not asked                          # sites du programme : pas de question
E.open_url("https://evil.example/login")
assert len(opened) == 2 and "evil.example" in asked[-1]        # refusé -> pas ouvert
answer[0] = True
E.open_url("https://discord.gg/abc")
assert opened[-1] == "https://discord.gg/abc"
assert E.url_host("https://ẹva.gg/x").startswith("xn--")       # faux « eva.gg » démasqué
E.open_url("https://ẹva.gg/x")
assert "xn--" in asked[-1]
E.open_url("javascript:alert(1)")                              # toujours bloqué (avertissement)
assert warned and opened[-1] != "javascript:alert(1)"

# 4) anciens réglages : seulement à côté du programme, pas dans le dossier parent, et seulement du JSON valide
parent = tempfile.mkdtemp()
app = os.path.join(parent, "EVA Ligue Locale")
os.makedirs(app)
E.app_dir = lambda: app
json.dump({"referents": {"X": "@everyone"}}, open(os.path.join(parent, "liquipedia_config.json"), "w"))
E.migrate_old_files()
assert not os.path.exists(E.CONFIG_PATH)                       # dossier parent ignoré
open(os.path.join(app, "liquipedia_config.json"), "w").write("[1, 2, 3]")
E.migrate_old_files()
assert not os.path.exists(E.CONFIG_PATH)                       # pas un fichier de réglages
json.dump({"heure_matchs": "20:00"}, open(os.path.join(app, "liquipedia_config.json"), "w"))
E.migrate_old_files()
assert E.load_config()["heure_matchs"] == "20:00"

# 5) empreinte SHA-256 du programme (Aide > À propos) et la même dans l'installateur
fp = E.program_fingerprint()
assert re.fullmatch(r"[0-9A-F]{64}", fp), fp   # même format que Get-FileHash
path = os.path.join(sys.argv[1], "Installer EVA Ligue Locale.pyw")
spec = importlib.util.spec_from_loader("inst", importlib.machinery.SourceFileLoader("inst", path))
I = importlib.util.module_from_spec(spec)
spec.loader.exec_module(I)
assert I.fingerprint(os.path.abspath(E.__file__)) == fp
print("OK security4")
