"""Corrections de sécurité v2.7 : modèles d'équipe sans presse-papiers, réponses trop lentes, différences sur
une page énorme, réglages oui/non en texte, ID trop longs, réglages supprimables à la désinstallation."""
import importlib.machinery, importlib.util, io, json, os, subprocess, sys, tempfile, time
sys.path.insert(0, sys.argv[1])
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()
import eva_ligue_locale as E

# 1) modèle d'équipe : valeurs dans l'adresse (#evall=…), lues par le script Chrome et le favori,
#    sans jamais lire le presse-papiers ; caractères wiki/HTML retirés ; adresse nettoyée ensuite
t = {"name": "Les Ours <b>{{x}}</b> [[y]]|z", "template": "les ours", "bracket": "Ours", "short": "LO"}
url = E.team_template_url(t)
assert url.startswith(E.TEAM_TEMPLATE_URL + "#evall=") and len(url) < 2000
assert "clipboard" not in E.TEAM_TEMPLATE_BOOKMARKLET

JS = r"""
const [,, file, href, mode] = process.argv;
let code = require('fs').readFileSync(file, 'utf8');
if (mode === 'bookmarklet') code = code.replace(/^javascript:/, '');
const url = new URL(href);
const fields = {}, alerts = [];
let clipboardRead = false, replaced = null;
global.location = { search: url.search, pathname: url.pathname, hostname: url.hostname, hash: url.hash };
Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { clipboard: {
  readText: async () => { clipboardRead = true; return 'secret'; } } } });
global.history = { replaceState: (a, b, u) => { replaced = u; } };
global.alert = (m) => alerts.push(m);
global.window = {};
const input = (n) => ({ set value(v) { fields[n] = v; }, dispatchEvent() {}, scrollIntoView() {}, focus() {} });
global.document = {
  getElementById: () => null, createElement: () => ({ style: {}, appendChild() {}, addEventListener() {} }),
  body: { appendChild() {} },
  querySelector: (sel) => { const m = sel.match(/name="(\w+)"/); return m ? input(m[1]) : null; },
};
eval(code);
setTimeout(() => console.log(JSON.stringify({ fields, clipboardRead, replaced, alerts })), 50);
"""
work = tempfile.mkdtemp()
js = os.path.join(work, "t.js")
open(js, "w").write(JS)
user_js = os.path.join(work, "s.user.js")
open(user_js, "w", encoding="utf-8").write(E.USERSCRIPT)
bm_js = os.path.join(work, "bm.js")
open(bm_js, "w", encoding="utf-8").write(E.TEAM_TEMPLATE_BOOKMARKLET)


def run_js(file, href, mode="script"):
    r = subprocess.run(["node", js, file, href, mode], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


for file, mode in ((user_js, "script"), (bm_js, "bookmarklet")):
    r = run_js(file, url, mode)
    assert r["fields"]["wpCreateName"] == "Les Ours bx/b yz", r          # < > { } [ ] | retirés
    assert r["fields"]["wpCreateTemplate"] == "les ours" and r["fields"]["wpCreateShortName"] == "LO"
    assert not r["clipboardRead"], r
    assert r["replaced"] == "/eva/Special:TeamTemplate?evall=1", r      # valeurs effacées de l'adresse
    r = run_js(file, E.TEAM_TEMPLATE_URL, mode)                            # sans valeurs : rien n'est rempli
    assert not r["fields"] and not r["clipboardRead"], r
r = run_js(bm_js, url.replace("liquipedia.net", "evil.example"), "bookmarklet")
assert not r["fields"] and r["alerts"], r                                 # favori : seulement sur liquipedia.net
r = run_js(user_js, E.TEAM_TEMPLATE_URL + "#evall=" + "A" * 5000)
assert not r["fields"], r                                                 # valeurs trop longues refusées


# 2) réponse qui arrive goutte à goutte : abandonnée au bout du délai total
class Drip(io.RawIOBase):
    def read(self, n=-1):
        time.sleep(0.05)
        return b" "


old_deadline, E.REQUEST_DEADLINE = E.REQUEST_DEADLINE, 0.3
t0 = time.time()
try:
    E.read_limited(Drip(), 10 ** 6)
    raise SystemExit("réponse lente acceptée")
except TimeoutError:
    pass
assert time.time() - t0 < 2


class SlowResp(Drip):
    def geturl(self):
        return "https://competitive.eva.gg/api/tournaments/1"
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


class SlowOpener:
    def open(self, req, timeout=None):
        return SlowResp()


real, E._OPENER = E._OPENER, SlowOpener()
try:
    E._api_get_once("/tournaments/1")
    raise SystemExit("ApiError attendue")
except E.ApiError as e:
    assert e.status == "timeout", e.status
E._OPENER, E.REQUEST_DEADLINE = real, old_deadline
assert E.read_limited(io.BytesIO(b"x" * 100), 10) == b"x" * 11        # taille limitée aussi

# 3) différences : une page Liquipedia énorme ne gèle plus la fenêtre
huge = "\n".join(f"|ligne {i}=" + "x" * 30 for i in range(200000))
t0 = time.time()
diff = E.wikitext_diff(huge, "{{DISPLAYTITLE:Test}}\n" + "\n".join(f"|p{i}=1" for i in range(300)))
assert time.time() - t0 < 10, time.time() - t0
assert diff.startswith("(page Liquipedia très longue")

# 4) réglages oui/non écrits en texte
cfg_path = os.path.join(tempfile.mkdtemp(), "c.json")
for value, expected in (("false", False), ("non", False), ("0", False), ("oui", True), ("true", True)):
    json.dump({"preparation_automatique": value}, open(cfg_path, "w"))
    assert E.load_config(cfg_path)["preparation_automatique"] is expected, value
json.dump({"preparation_automatique": "peut-être"}, open(cfg_path, "w"))
try:
    E.load_config(cfg_path)
    raise SystemExit("ConfigError attendue")
except E.ConfigError:
    pass

# 5) ID de tournoi : 25 chiffres au plus
assert E.extract_tournament_id("1" * 1000) is None
assert E.extract_tournament_id("https://competitive.eva.gg/fr/tournaments/" + "9" * 40 + "/") is None
assert E.extract_tournament_id("https://competitive.eva.gg/fr/tournaments/2395738311350114303/x") == "2395738311350114303"
assert E.extract_tournament_id("2395738311350114303") == "2395738311350114303"

# 6) désinstallation : « supprimer aussi mes réglages » n'enlève que les fichiers du programme
path = os.path.join(sys.argv[1], "Installer EVA Ligue Locale.pyw")
spec = importlib.util.spec_from_loader("inst", importlib.machinery.SourceFileLoader("inst", path))
I = importlib.util.module_from_spec(spec)
spec.loader.exec_module(I)
folder = os.path.join(tempfile.mkdtemp(), "EVA Ligue Locale")
os.makedirs(folder)
for name in ("liquipedia_config.json", "eva_suivi.json", "liquipedia_equipes.json", ".tmp-x.json", "a moi.txt"):
    open(os.path.join(folder, name), "w").close()
assert I.remove_settings(folder) == 4 and os.listdir(folder) == ["a moi.txt"]
os.remove(os.path.join(folder, "a moi.txt"))
I.remove_settings(folder)
assert not os.path.exists(folder)
assert I.settings_dir({"APPDATA": r"C:\Users\Moi\AppData\Roaming"}).endswith("EVA Ligue Locale")
assert I.fingerprint(os.path.abspath(E.__file__)) == E.program_fingerprint()
print("OK security5")
