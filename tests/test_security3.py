"""Corrections de sécurité v2.5 : gzip plafonné, JSON strict, nombres, noms de fichiers, CSV,
dossier du programme retiré des modules, script Chrome et favori limités à Liquipedia."""
import gzip, json, os, subprocess, sys, tempfile, zlib
sys.path.insert(0, sys.argv[1])
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()
import eva_ligue_locale as E

# 1) gzip : une « bombe » (10 Mo compressés -> plusieurs Go) est refusée sans tout décompresser
bomb = gzip.compress(b"\0" * (E.MAX_RESPONSE_BYTES + 10))
try:
    E.gunzip_limited(bomb)
    raise SystemExit("bombe gzip acceptée")
except E.LiquipediaError as e:
    assert "trop grosse" in str(e)
assert E.gunzip_limited(gzip.compress(b'{"ok":1}')) == b'{"ok":1}'
try:
    E.gunzip_limited(gzip.compress(b"x" * 1000)[:-12])  # coupé en route
    raise SystemExit("gzip incomplet accepté")
except (ValueError, zlib.error):
    pass

# 2) JSON : NaN / Infinity refusés ; nombres infinis ou énormes ignorés
for bad in ('{"a": NaN}', '{"a": Infinity}', '[-Infinity]'):
    try:
        E.json_strict(bad)
        raise SystemExit(f"accepté : {bad}")
    except ValueError:
        pass
assert E.json_strict('{"a": 1.5}') == {"a": 1.5}
assert E._num(float("inf")) is None and E._num(float("nan")) is None and E._num(1e13) is None and E._num(12) == 12
path = os.path.join(tempfile.mkdtemp(), "x.json")
open(path, "w").write('{"pause_auto_minutes": Infinity}')
try:
    E.read_json_file(path)
    raise SystemExit("Infinity accepté dans un fichier local")
except ValueError:
    pass

# 3) nombres tapés : « inf » ou « 1e999 » ne font plus planter
for bad in ("inf", "1e999", "nan", "abc", ""):
    try:
        E.to_int(bad, 0, 30)
        raise SystemExit(f"accepté : {bad}")
    except ValueError:
        pass
assert E.to_int("2,5", 0, 30) == 2 and E.to_int("99", 0, 30) == 30 and E.to_int("-4", 0, 30) == 0

# réglages : points qui ne sont pas des nombres refusés (ils iraient tels quels dans la page)
cfg_path = os.path.join(tempfile.mkdtemp(), "c.json")
for bad in ({"points": {"1": ["}}{{Foo", 85]}}, {"points": {"1": [True]}}, {"mois_par_split": {"1": [3]}}):
    json.dump(bad, open(cfg_path, "w"))
    try:
        E.load_config(cfg_path)
        raise SystemExit(f"accepté : {bad}")
    except E.ConfigError:
        pass
json.dump({"points": {"1": [100, 85.5]}}, open(cfg_path, "w"))
assert E.load_config(cfg_path)["points"]["1"] == [100, 85.5]

# 4) noms de fichiers réservés de Windows, même avec des espaces ou des chiffres en exposant
for name in ("con .txt", "COM¹.txt", "nul", "Lpt3 .md", "CONOUT$"):
    assert E.safe_filename(name).startswith("_"), (name, E.safe_filename(name))
assert E.safe_filename("League_Local/2026/Lille/November") == "League_Local_2026_Lille_November"
assert "\x7f" not in E.safe_filename("a\x7fb")

# 5) CSV : formules Excel neutralisées, y compris en caractères pleine largeur
for v in ("=1+1", "＝HYPERLINK(1)", "＋1", "－1", "＠SUM(1)", "@x"):
    assert E.csv_cell(v).startswith("'"), v
row = {k: "" for k, _ in E.NOTABILITY_COLUMNS}
row.update(player="Joueur;1", detail="a;b")
tsv = E.notability_csv([row], delimiter="\t").splitlines()[1].split("\t")
assert tsv[0] == "Joueur;1" and tsv[-1] == "a;b", tsv  # le « ; » d'un nom ne crée plus de colonne

# 6) le dossier du programme est retiré des modules avant tout import (faux calendar.py ignoré)
src = open(os.path.join(sys.argv[1], "eva_ligue_locale.py"), encoding="utf-8").read()
head = src[:src.index("import calendar\n")]
folder = tempfile.mkdtemp()
open(os.path.join(folder, "calendar.py"), "w").write("raise SystemExit('FAUX MODULE CHARGE')\n")
open(os.path.join(folder, "EVA Ligue Locale.pyw"), "w", encoding="utf-8").write(
    head + "import calendar\nprint('OK', calendar.__file__)\n")
out = subprocess.run([sys.executable, os.path.join(folder, "EVA Ligue Locale.pyw")], capture_output=True, text=True,
                     cwd=tempfile.gettempdir(), timeout=60)
assert out.stdout.startswith("OK") and folder not in out.stdout, (out.stdout, out.stderr)
inst = open(os.path.join(sys.argv[1], "Installer EVA Ligue Locale.pyw"), encoding="utf-8").read()
ihead = inst[:inst.index("import re\n")]
open(os.path.join(folder, "re.py"), "w").write("raise SystemExit('FAUX MODULE CHARGE')\n")
open(os.path.join(folder, "Installer.pyw"), "w", encoding="utf-8").write(ihead + "import re\nprint('OK', re.__file__)\n")
out = subprocess.run([sys.executable, os.path.join(folder, "Installer.pyw")], capture_output=True, text=True, timeout=60)
assert out.stdout.startswith("OK") and folder not in out.stdout, (out.stdout, out.stderr)

# 7) Bloc-notes : jamais cherché par son nom seul
os.environ["SystemRoot"] = tempfile.mkdtemp()
assert E.windows_notepad() is None

# 8) script Chrome : rien n'est collé hors des pages League_Local/… (ou User:…), même ouvert depuis un lien
JS = r"""
const script = require('fs').readFileSync(process.argv[2], 'utf8');
const url = new URL(process.argv[3]);
let pasted = null, previewed = false, clipboardRead = false;
const box = { value: '' };
global.location = { search: url.search, pathname: url.pathname, hostname: url.hostname };
Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { clipboard: { readText: async () => { clipboardRead = true; return '{{DISPLAYTITLE:Test}}\nx'; } } } });
global.window = {};
global.document = {
  getElementById: (id) => id === 'wpTextbox1' ? new Proxy(box, { set(t, k, v) { if (k === 'value') pasted = v; t[k] = v; return true; } })
                    : id === 'wpPreview' ? { click() { previewed = true; } } : null,
  createElement: () => ({ style: {}, appendChild() {}, addEventListener() {} }),
  body: { appendChild() {} }, querySelector: () => null,
};
eval(script);
setTimeout(() => console.log(JSON.stringify({ clipboardRead, pasted: pasted !== null, previewed })), 50);
"""
js_file = os.path.join(tempfile.mkdtemp(), "t.js")
user_js = os.path.join(os.path.dirname(js_file), "s.user.js")
open(js_file, "w").write(JS)
open(user_js, "w", encoding="utf-8").write(E.USERSCRIPT)


def userscript(url):
    r = subprocess.run(["node", js_file, user_js, url], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


ok = userscript("https://liquipedia.net/eva/index.php?title=League_Local/2026/Lille/November&action=edit&evall=1")
assert ok == {"clipboardRead": True, "pasted": True, "previewed": True}, ok
for url in ("https://liquipedia.net/eva/index.php?title=Main_Page&action=edit&evall=1",
            "https://liquipedia.net/eva/index.php?title=Special:Preferences&action=edit&evall=1",
            "https://liquipedia.net/eva/index.php?title=League_Local/2026/Lille/November&action=edit"):
    r = userscript(url)
    assert r == {"clipboardRead": False, "pasted": False, "previewed": False}, (url, r)
assert userscript("https://liquipedia.net/eva/index.php?title=User:Enferno/Test&action=edit&evall=1")["pasted"]

# favori : vérifie aussi le site (pas seulement le chemin de la page)
assert "location.hostname!=='liquipedia.net'" in E.TEAM_TEMPLATE_BOOKMARKLET
print("OK security3")
