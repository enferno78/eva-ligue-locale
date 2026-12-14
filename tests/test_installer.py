"""Installateur : copie, raccourcis (commandes PowerShell simulées), « Applications installées », désinstallation."""
import importlib.machinery, importlib.util, os, sys, tempfile, types

_path = os.path.join(sys.argv[1], "Installer EVA Ligue Locale.pyw")
spec = importlib.util.spec_from_loader("installer", importlib.machinery.SourceFileLoader("installer", _path))
I = importlib.util.module_from_spec(spec)
spec.loader.exec_module(I)

# PowerShell : jamais cherché par son nom seul (sinon un faux powershell.exe du dossier courant serait lancé)
os.environ["SystemRoot"] = tempfile.mkdtemp()
try:
    I.powershell()
    raise SystemExit("RuntimeError attendue")
except RuntimeError:
    pass
I.powershell = lambda: r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"

src = sys.argv[1]
root = tempfile.mkdtemp()
dest = os.path.join(root, "Programs", "EVA Ligue Locale")

# dossier d'installation
assert I.install_dir({"LOCALAPPDATA": r"C:\Users\Moi\AppData\Local"}, exe=r"C:\Python312\pythonw.exe").endswith(
    os.path.join("Programs", "EVA Ligue Locale"))
store = r"C:\Users\Moi\AppData\Local\Microsoft\WindowsApps\PythonSoftwareFoundation.Python.3.12_x\pythonw.exe"
assert I.store_python(store) and not I.store_python(r"C:\Python312\pythonw.exe")
assert I.install_dir({"USERPROFILE": r"C:\Users\Moi", "LOCALAPPDATA": "x"}, exe=store) == os.path.join(r"C:\Users\Moi", "EVA Ligue Locale")
assert I.read_version(src) and I.read_version(src)[0].isdigit()

# PowerShell simulé : on vérifie la commande et les variables, sans rien lancer
calls = []


class R:
    def __init__(self, out="", code=0, err=""):
        self.stdout, self.returncode, self.stderr = out, code, err


def fake_run(cmd, env=None, **kw):
    calls.append((cmd, env, kw))
    folders = env["EVA_FOLDERS"].split("|") if env.get("EVA_FOLDERS") else []
    return R("\n".join(f"C:\\{f}\\EVA Ligue Locale.lnk" for f in folders))


reg = {}
fake_winreg = types.SimpleNamespace(
    HKEY_CURRENT_USER="HKCU", REG_SZ=1, REG_DWORD=4,
    CreateKey=lambda hive, key: _Key(key),
    SetValueEx=lambda k, name, _r, typ, value: reg.setdefault(k.key, {}).__setitem__(name, value),
    DeleteKey=lambda hive, key: _delete(key),
)


def _delete(key):  # comme winreg : FileNotFoundError si la clé n'existe pas
    if key not in reg:
        raise FileNotFoundError(key)
    del reg[key]


class _Key:
    def __init__(self, key): self.key = key
    def __enter__(self): return self
    def __exit__(self, *a): return False


exe = os.path.join(root, "python.exe")
open(exe, "w").close(); open(os.path.join(root, "pythonw.exe"), "w").close()
assert I.pythonw(exe) == os.path.join(root, "pythonw.exe")    # pas de fenêtre noire

report = I.install(src, dest, {"bureau": True, "menu": True, "windows": False}, run=fake_run, exe=exe, winreg=fake_winreg)
for name in (I.MAIN_FILE, "eva_ligue_locale.py", "LISEZMOI.txt", "EVA Ligue Locale.ico", I.INSTALLER_FILE):
    assert os.path.isfile(os.path.join(dest, name)), name
assert not [f for f in os.listdir(dest) if f.endswith(".nouveau")]
assert any("raccourci(s) créés" in line for line in report) and any("Applications installées" in line for line in report), report

# 1er appel : on enlève le raccourci « démarrage de Windows » non voulu ; 2e : création bureau + menu
(rm_cmd, rm_env, _), (mk_cmd, mk_env, mk_kw) = calls
assert rm_env["EVA_FOLDERS"] == "Startup" and "Remove-Item -LiteralPath" in rm_cmd[-1]
assert mk_env["EVA_FOLDERS"] == "Desktop|Programs"
assert mk_cmd[1:4] == ["-NoProfile", "-NonInteractive", "-Command"] and "-EncodedCommand" not in mk_cmd
script = mk_cmd[-1]
assert dest not in script and "EVA Ligue Locale.pyw" not in script        # chemins seulement dans les variables
assert mk_env["EVA_TARGET"] == os.path.join(root, "pythonw.exe")
assert mk_env["EVA_ARGS"] == f'"{os.path.join(dest, I.MAIN_FILE)}"'
assert mk_env["EVA_ARGS_STARTUP"].endswith("--reduit") and mk_env["EVA_WORKDIR"] == dest
assert mk_env["EVA_ICON"].endswith("EVA Ligue Locale.ico") and mk_kw["timeout"] == 90

entry = reg[I.REG_KEY]
assert entry["DisplayName"] == "EVA Ligue Locale" and entry["DisplayVersion"] == I.read_version(src)
assert entry["UninstallString"] == f'"{os.path.join(root, "pythonw.exe")}" "{os.path.join(dest, I.INSTALLER_FILE)}" --desinstaller'
assert entry["NoModify"] == 1 and entry["EstimatedSize"] > 50
assert I.installed_version(dest) == I.read_version(src)

# mise à jour avec « lancer avec Windows » : raccourci de démarrage créé, autres réglages gardés
calls.clear()
open(os.path.join(dest, "eva_ligue_locale.py"), "a", encoding="utf-8").write("\n# vieux\n")
I.install(src, dest, {"bureau": True, "menu": False, "windows": True}, run=fake_run, exe=exe, winreg=fake_winreg)
assert calls[0][1]["EVA_FOLDERS"] == "Programs" and calls[1][1]["EVA_FOLDERS"] == "Desktop|Startup"
assert "# vieux" not in open(os.path.join(dest, "eva_ligue_locale.py"), encoding="utf-8").read()

# PowerShell en échec : l'installation se termine quand même, avec le chemin du programme
calls.clear()
report = I.install(src, dest, {"bureau": True}, run=lambda c, env=None, **k: R(code=1, err="refusé"), exe=exe, winreg=fake_winreg)
assert any("Raccourcis impossibles" in line and I.MAIN_FILE in line for line in report), report

# fichiers manquants à côté de l'installateur
empty = tempfile.mkdtemp()
try:
    I.install(empty, os.path.join(root, "x"), {}, run=fake_run, exe=exe, winreg=fake_winreg)
    raise SystemExit("RuntimeError attendue")
except RuntimeError as e:
    assert "Décompresse" in str(e)

# Python du Store : pas d'entrée dans le registre (elle serait redirigée)
reg.clear()
I.install(src, os.path.join(root, "store"), {"bureau": True}, run=fake_run, exe=store, winreg=fake_winreg)
assert not reg

# désinstallation : raccourcis, registre et fichiers enlevés ; un fichier étranger n'est pas supprimé
I.register(dest, "2.4", exe, fake_winreg)
calls.clear()
open(os.path.join(dest, "a moi.txt"), "w").close()
os.makedirs(os.path.join(dest, "__pycache__"), exist_ok=True)
open(os.path.join(dest, "__pycache__", "eva_ligue_locale.cpython-312.pyc"), "w").close()
open(os.path.join(dest, "__pycache__", "autre.pyc"), "w").close()      # pas à nous : gardé
I.uninstall(dest, run=fake_run, winreg=fake_winreg)
assert os.listdir(os.path.join(dest, "__pycache__")) == ["autre.pyc"]
os.remove(os.path.join(dest, "__pycache__", "autre.pyc"))
I.uninstall(dest, run=fake_run, winreg=fake_winreg)
assert calls[0][1]["EVA_FOLDERS"] == "Desktop|Programs|Startup" and I.REG_KEY not in reg
assert os.listdir(dest) == ["a moi.txt"]
os.remove(os.path.join(dest, "a moi.txt"))
I.uninstall(dest, run=fake_run, winreg=fake_winreg)
assert not os.path.exists(dest)
print("OK installer")
