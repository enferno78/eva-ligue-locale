"""Installateur d'EVA Ligue Locale (Windows) : double-clic sur ce fichier.

- copie le programme dans %LOCALAPPDATA%\\Programs\\EVA Ligue Locale (pas besoin d'être administrateur) ;
- crée les raccourcis : bureau, menu Démarrer et, si tu le veux, lancement avec Windows (réduit) ;
- ajoute le programme dans « Applications installées » (pour le désinstaller comme les autres) ;
- les réglages (%APPDATA%\\EVA Ligue Locale) ne sont jamais touchés : une mise à jour les garde.

Les raccourcis sont créés par PowerShell (WScript.Shell). Les chemins lui sont donnés par des variables
d'environnement, jamais collés dans la commande.
"""
import os
import sys

# Double-clic depuis le dossier téléchargé : Python chercherait d'abord les modules dans ce dossier
# (un faux shutil.py ou subprocess.py y serait exécuté). L'installateur n'a besoin d'aucun module à côté.
if (__name__ == "__main__" and sys.path and sys.path[0]
        and os.path.normcase(os.path.abspath(sys.path[0])) == os.path.normcase(os.path.dirname(os.path.abspath(__file__)))):
    del sys.path[0]

import re
import shutil
import subprocess

APP_NAME = "EVA Ligue Locale"
MAIN_FILE = "EVA Ligue Locale.pyw"
INSTALLER_FILE = "Installer EVA Ligue Locale.pyw"
FILES = [MAIN_FILE, "eva_ligue_locale.py", "LISEZMOI.txt", "EVA Ligue Locale.user.js", "version_info.txt",
         "EVA Ligue Locale.ico", INSTALLER_FILE]
REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\EVALigueLocale"
SHORTCUT_FOLDERS = {"bureau": "Desktop", "menu": "Programs", "windows": "Startup"}

PS_CREATE = (
    "$ErrorActionPreference = 'Stop'; $sh = New-Object -ComObject WScript.Shell; "
    "foreach ($f in $env:EVA_FOLDERS.Split('|')) { "
    "$dir = [Environment]::GetFolderPath($f); if (-not $dir) { continue }; "
    "$path = Join-Path $dir ($env:EVA_NAME + '.lnk'); $l = $sh.CreateShortcut($path); "
    "$l.TargetPath = $env:EVA_TARGET; "
    "if ($f -eq 'Startup') { $l.Arguments = $env:EVA_ARGS_STARTUP } else { $l.Arguments = $env:EVA_ARGS }; "
    "$l.WorkingDirectory = $env:EVA_WORKDIR; if ($env:EVA_ICON) { $l.IconLocation = $env:EVA_ICON + ',0' }; "
    "$l.Description = 'Pages Liquipedia des ligues locales EVA'; $l.Save(); Write-Output $path }"
)
PS_REMOVE = (
    "foreach ($f in $env:EVA_FOLDERS.Split('|')) { "
    "$dir = [Environment]::GetFolderPath($f); if (-not $dir) { continue }; "
    "$path = Join-Path $dir ($env:EVA_NAME + '.lnk'); "
    "if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force; Write-Output $path } }"
)


def here():
    return os.path.dirname(os.path.abspath(__file__))


def read_version(folder):
    """Version écrite dans eva_ligue_locale.py (APP_VERSION = "2.4"), sans lancer le programme."""
    try:
        with open(os.path.join(folder, "eva_ligue_locale.py"), encoding="utf-8") as f:
            m = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', f.read(), re.M)
        return m.group(1) if m else ""
    except OSError:
        return ""


def fingerprint(path):
    """Empreinte SHA-256 d'un fichier, au format de Get-FileHash (la même que dans Aide > À propos)."""
    import hashlib
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return ""
    return h.hexdigest().upper()


def store_python(exe=None):
    """Python du Microsoft Store : ses écritures dans AppData sont redirigées ailleurs."""
    exe = (exe or sys.executable or "").lower()
    return "windowsapps" in exe or "pythonsoftwarefoundation" in exe


def install_dir(env=None, exe=None):
    env = os.environ if env is None else env
    if store_python(exe):  # dossier hors AppData, sinon les raccourcis ne trouveraient pas le programme
        return os.path.join(env.get("USERPROFILE") or os.path.expanduser("~"), APP_NAME)
    base = env.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    return os.path.join(base, "Programs", APP_NAME)


def pythonw(exe=None):
    """pythonw.exe (pas de fenêtre noire) à côté du python qui lance l'installateur."""
    exe = exe or sys.executable or "pythonw.exe"
    folder, name = os.path.split(exe)
    if name.lower() == "python.exe":
        cand = os.path.join(folder, "pythonw.exe")
        if os.path.isfile(cand):
            return cand
    return exe


def missing_files(src):
    return [f for f in (MAIN_FILE, "eva_ligue_locale.py") if not os.path.isfile(os.path.join(src, f))]


def program_running():
    """Windows : le programme est-il ouvert ? (il crée un verrou « Local\\EVALigueLocale »)."""
    if not sys.platform.startswith("win"):
        return False
    try:
        import ctypes
        k = ctypes.windll.kernel32
        k.OpenMutexW.restype = ctypes.c_void_p
        h = k.OpenMutexW(0x00100000, False, "Local\\EVALigueLocale")  # SYNCHRONIZE
        if h:
            k.CloseHandle(ctypes.c_void_p(h))
            return True
    except Exception:
        pass
    return False


def copy_files(src, dest):
    """Copie les fichiers du programme ; renvoie la liste des fichiers copiés."""
    if os.path.normcase(os.path.abspath(src)) == os.path.normcase(os.path.abspath(dest)):
        return [f for f in FILES if os.path.isfile(os.path.join(dest, f))]
    os.makedirs(dest, exist_ok=True)
    done = []
    for name in FILES:
        path = os.path.join(src, name)
        if os.path.isfile(path):
            tmp = os.path.join(dest, name + ".nouveau")
            shutil.copy2(path, tmp)
            os.replace(tmp, os.path.join(dest, name))  # remplacement d'un coup (mise à jour)
            done.append(name)
    return done


def powershell():
    """Chemin complet de PowerShell. Jamais « powershell.exe » tout court : Windows irait d'abord le chercher
    dans le dossier courant (le dossier téléchargé), où un faux programme pourrait traîner."""
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    path = os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    if not os.path.isfile(path):
        raise RuntimeError("PowerShell introuvable")
    return path


def shortcut_env(dest, folders, exe=None):
    main = os.path.join(dest, MAIN_FILE)
    icon = os.path.join(dest, "EVA Ligue Locale.ico")
    env = dict(os.environ)
    env.update({
        "EVA_FOLDERS": "|".join(folders),
        "EVA_NAME": APP_NAME,
        "EVA_TARGET": pythonw(exe),
        "EVA_ARGS": f'"{main}"',
        "EVA_ARGS_STARTUP": f'"{main}" --reduit',
        "EVA_WORKDIR": dest,
        "EVA_ICON": icon if os.path.isfile(icon) else "",
    })
    return env


def run_powershell(script, env, run=subprocess.run):
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    r = run([powershell(), "-NoProfile", "-NonInteractive", "-Command", script], env=env,
            capture_output=True, text=True, errors="replace", timeout=90, creationflags=flags)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "PowerShell a échoué").strip()[:500])
    return [line.strip() for line in (r.stdout or "").splitlines() if line.strip()]


def create_shortcuts(dest, folders, run=subprocess.run, exe=None):
    if not folders:
        return []
    return run_powershell(PS_CREATE, shortcut_env(dest, folders, exe), run)


def remove_shortcuts(folders, run=subprocess.run):
    env = dict(os.environ)
    env.update({"EVA_FOLDERS": "|".join(folders), "EVA_NAME": APP_NAME})
    return run_powershell(PS_REMOVE, env, run)


def register(dest, version, exe=None, winreg=None):
    """« Applications installées » de Windows (HKCU : pas besoin d'être administrateur)."""
    if winreg is None:
        import winreg
    target = pythonw(exe)
    size = 0
    for name in FILES:
        try:
            size += os.path.getsize(os.path.join(dest, name))
        except OSError:
            pass
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG_KEY) as k:
        values = {
            "DisplayName": APP_NAME,
            "DisplayVersion": version,
            "InstallLocation": dest,
            "DisplayIcon": os.path.join(dest, "EVA Ligue Locale.ico"),
            "UninstallString": f'"{target}" "{os.path.join(dest, INSTALLER_FILE)}" --desinstaller',
        }
        for name, value in values.items():
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
        for name, value in (("NoModify", 1), ("NoRepair", 1), ("EstimatedSize", max(1, size // 1024))):
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, value)


def unregister(winreg=None):
    if winreg is None:
        import winreg
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, REG_KEY)
    except OSError:
        pass


def installed_version(dest):
    return read_version(dest) if os.path.isfile(os.path.join(dest, MAIN_FILE)) else ""


def install(src, dest, options, run=subprocess.run, exe=None, winreg=None):
    """options : {"bureau", "menu", "windows"} -> bool. Renvoie un compte rendu (liste de lignes)."""
    report = []
    missing = missing_files(src)
    if missing:
        raise RuntimeError("Fichiers manquants à côté de l'installateur : " + ", ".join(missing)
                           + ". Décompresse tout le dossier avant de lancer l'installateur.")
    copied = copy_files(src, dest)
    report.append(f"{len(copied)} fichier(s) copiés dans {dest}")
    wanted = [SHORTCUT_FOLDERS[k] for k in ("bureau", "menu", "windows") if options.get(k)]
    unwanted = [SHORTCUT_FOLDERS[k] for k in ("bureau", "menu", "windows") if not options.get(k)]
    if unwanted:
        try:
            remove_shortcuts(unwanted, run)
        except (OSError, RuntimeError, subprocess.SubprocessError):
            pass
    try:
        made = create_shortcuts(dest, wanted, run, exe)
        report.append(f"{len(made)} raccourci(s) créés")
    except (OSError, RuntimeError, subprocess.SubprocessError) as e:
        report.append(f"Raccourcis impossibles à créer ({e}). Lance le programme depuis : "
                      f"{os.path.join(dest, MAIN_FILE)}")
    if not store_python(exe):
        try:
            register(dest, read_version(dest), exe, winreg)
            report.append("Ajouté dans « Applications installées »")
        except (OSError, ImportError):
            pass
    return report


def uninstall(dest, run=subprocess.run, winreg=None):
    """Enlève raccourcis, entrée « Applications installées » et fichiers du programme ; garde les réglages."""
    try:
        remove_shortcuts(list(SHORTCUT_FOLDERS.values()), run)
    except (OSError, RuntimeError, subprocess.SubprocessError):
        pass
    try:
        unregister(winreg)
    except ImportError:
        pass
    for name in FILES:
        try:
            os.remove(os.path.join(dest, name))
        except OSError:
            pass
    cache = os.path.join(dest, "__pycache__")
    if os.path.isdir(cache) and not os.path.islink(cache) and not is_junction(cache):
        for name in os.listdir(cache):  # seulement les fichiers compilés du programme
            if name.startswith("eva_ligue_locale.") and name.endswith(".pyc"):
                try:
                    os.remove(os.path.join(cache, name))
                except OSError:
                    pass
        try:
            os.rmdir(cache)
        except OSError:
            pass
    try:
        os.rmdir(dest)  # seulement s'il est vide (rien d'autre n'est supprimé)
    except OSError:
        pass


def is_junction(path):
    """Point de jonction Windows (lien vers un autre dossier) : on n'y supprime rien."""
    try:
        if hasattr(os.path, "isjunction"):
            return os.path.isjunction(path)
        return bool(getattr(os.lstat(path), "st_file_attributes", 0) & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT
    except OSError:
        return True


SETTINGS_FILES = ("liquipedia_config.json", "eva_suivi.json", "liquipedia_equipes.json")


def settings_dir(env=None):
    env = os.environ if env is None else env
    base = env.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
    return os.path.join(base, APP_NAME)


def remove_settings(folder=None):
    """Supprime tes réglages (référents, noms d'équipes, suivi des mois) : seulement les fichiers du programme."""
    folder = folder or settings_dir()
    if not os.path.isdir(folder) or os.path.islink(folder) or is_junction(folder):
        return 0
    n = 0
    for name in os.listdir(folder):
        if name in SETTINGS_FILES or (name.startswith(".tmp-") and name.endswith(".json")):
            try:
                os.remove(os.path.join(folder, name))
                n += 1
            except OSError:
                pass
    try:
        os.rmdir(folder)
    except OSError:
        pass
    return n


def launch(dest, exe=None):
    flags = getattr(subprocess, "DETACHED_PROCESS", 0)
    subprocess.Popen([pythonw(exe), os.path.join(dest, MAIN_FILE)], cwd=dest, creationflags=flags, close_fds=True)


# ---------------------------------------------------------------- fenêtre
def ask_remove_settings(root):
    from tkinter import messagebox
    if messagebox.askyesno(APP_NAME, (
            "Supprimer aussi tes réglages ?\n\n(référents des salles, noms d'équipes, suivi des mois, "
            f"dans {settings_dir()})\n\nNon = ils restent, pour une prochaine installation."),
            default=messagebox.NO, parent=root):
        remove_settings()


def gui(argv):
    import tkinter as tk
    from tkinter import messagebox, ttk

    src, dest = here(), install_dir()
    root = tk.Tk()
    root.title(f"Installer {APP_NAME}")
    root.resizable(False, False)
    icon = os.path.join(src, "EVA Ligue Locale.ico")
    if sys.platform.startswith("win") and os.path.isfile(icon):
        try:
            root.iconbitmap(default=icon)
        except tk.TclError:
            pass

    if "--desinstaller" in argv:
        root.withdraw()
        if messagebox.askyesno(f"Désinstaller {APP_NAME}", (
                f"Enlever {APP_NAME} de cet ordinateur ?\n\nLes raccourcis et le programme sont supprimés.")):
            uninstall(dest)
            ask_remove_settings(root)
            messagebox.showinfo(APP_NAME, "C'est désinstallé.")
        root.destroy()
        return

    new, old = read_version(src), installed_version(dest)
    frame = ttk.Frame(root, padding=18)
    frame.pack(fill="both", expand=True)
    title = f"{APP_NAME} {new}".strip()
    ttk.Label(frame, text=title, font=("Segoe UI", 15, "bold")).pack(anchor="w")
    if old:
        intro = (f"La version {old} est déjà installée : elle va être remplacée par la {new}. "
                 "Tes réglages sont gardés.")
    else:
        intro = "Le programme va être installé pour toi (pas besoin d'être administrateur)."
    ttk.Label(frame, text=intro, wraplength=460, justify="left", padding=(0, 8)).pack(anchor="w")
    ttk.Label(frame, text=f"Dossier : {dest}", foreground="#555555", wraplength=460).pack(anchor="w")
    fp = fingerprint(os.path.join(src, MAIN_FILE))
    if fp:  # pour vérifier une copie reçue de quelqu'un : même empreinte que celle donnée par l'auteur
        ttk.Label(frame, text=f"Empreinte : {fp}", foreground="#555555", wraplength=460,
                  font=("Consolas", 8)).pack(anchor="w", pady=(4, 0))
    if not sys.platform.startswith("win"):
        ttk.Label(frame, text="Cet installateur est fait pour Windows.", foreground="#b42318").pack(anchor="w")
    if store_python():
        ttk.Label(frame, wraplength=460, justify="left", foreground="#a15c00", text=(
            "Python vient du Microsoft Store : si les raccourcis ne marchent pas, installe Python depuis "
            "python.org puis relance l'installateur.")).pack(anchor="w", pady=(6, 0))

    opts = {"bureau": tk.BooleanVar(value=True), "menu": tk.BooleanVar(value=True),
            "windows": tk.BooleanVar(value=False), "lancer": tk.BooleanVar(value=True)}
    box = ttk.Frame(frame, padding=(0, 12))
    box.pack(fill="x")
    ttk.Checkbutton(box, text="Raccourci sur le bureau", variable=opts["bureau"]).pack(anchor="w")
    ttk.Checkbutton(box, text="Raccourci dans le menu Démarrer", variable=opts["menu"]).pack(anchor="w")
    ttk.Checkbutton(box, text="Lancer avec Windows, réduit (pour la préparation automatique)",
                    variable=opts["windows"]).pack(anchor="w")
    ttk.Checkbutton(box, text="Lancer le programme à la fin", variable=opts["lancer"]).pack(anchor="w")

    def do_install():
        if program_running() and not messagebox.askokcancel(APP_NAME, (
                "EVA Ligue Locale est ouvert. Ferme-le d'abord (sinon il garde l'ancienne version jusqu'à "
                "sa prochaine ouverture).\n\nContinuer quand même ?"), parent=root):
            return
        btn.configure(state="disabled")
        root.configure(cursor="watch")
        root.update()
        try:
            report = install(src, dest, {k: v.get() for k, v in opts.items()})
        except (OSError, RuntimeError) as e:
            messagebox.showerror(APP_NAME, f"Installation impossible : {e}", parent=root)
            btn.configure(state="normal")
            root.configure(cursor="")
            return
        root.configure(cursor="")
        if opts["lancer"].get():
            try:
                launch(dest)
            except OSError as e:
                report.append(f"Lancement impossible : {e}")
        messagebox.showinfo(APP_NAME, "C'est installé.\n\n" + "\n".join(f"• {line}" for line in report)
                            + "\n\nTu peux supprimer le dossier téléchargé.", parent=root)
        root.destroy()

    def do_uninstall():
        if messagebox.askyesno(f"Désinstaller {APP_NAME}", (
                "Enlever le programme et ses raccourcis ?"), parent=root):
            uninstall(dest)
            ask_remove_settings(root)
            messagebox.showinfo(APP_NAME, "C'est désinstallé.", parent=root)
            root.destroy()

    bar = ttk.Frame(frame)
    bar.pack(fill="x")
    btn = ttk.Button(bar, text="Mettre à jour" if old else "Installer", command=do_install)
    btn.pack(side="right")
    ttk.Button(bar, text="Annuler", command=root.destroy).pack(side="right", padx=6)
    if old:
        ttk.Button(bar, text="Désinstaller", command=do_uninstall).pack(side="left")
    btn.focus_set()
    root.bind("<Return>", lambda e: do_install())
    root.mainloop()


if __name__ == "__main__":
    gui(sys.argv[1:])
