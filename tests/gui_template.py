"""« Vérifier les équipes » : bouton « Créer le modèle » qui prépare le formulaire Liquipedia."""
import json, os, sys, tempfile, time
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()  # réglages de test isolés
sys.path.insert(0, sys.argv[1])
import eva_ligue_locale as E
E.DEFAULT_CONFIG["assistant_fait"] = True
E.fetch_ll_cities = lambda: []
opened, shown = [], []
E.open_url = opened.append
E.messagebox.showinfo = lambda *a, **k: shown.append(a)
app = E.App(); app.update()
app.show_missing_teams([("Nova", "Nova"), ("Up", "Up (Amiens)")], {"Nova": ["Nova Esport"]}, 10)
app.update()
win = app._teams_win
buttons = []
def walk(w):
    for c in w.winfo_children():
        if c.winfo_class() == "TButton":
            buttons.append(c)
        walk(c)
walk(win)
create = [b for b in buttons if b["text"] == "Créer le modèle"]
assert len(create) == 2
import base64
def payload(url):
    assert url.startswith("https://liquipedia.net/eva/Special:TeamTemplate?evall=1#evall="), url
    code = url.split("#evall=", 1)[1]
    return json.loads(base64.urlsafe_b64decode(code + "=" * (-len(code) % 4)).decode("utf-8"))
app.clipboard_clear(); app.clipboard_append("rien")
create[1].invoke()
assert payload(opened[-1]) == {"name": "Up (Amiens)", "template": "up (amiens)", "bracket": "Up", "short": "UP"}
assert app.clipboard_get() == "rien"          # le presse-papiers n'est plus utilisé pour les modèles
create[0].invoke()  # la suggestion remplie dans la case est utilisée
assert payload(opened[-1])["name"] == "Nova Esport"
[b for b in buttons if b["text"] == "Installer le favori (1 fois)"][0].invoke()
assert app.clipboard_get() == E.TEAM_TEMPLATE_BOOKMARKLET and shown
app.destroy()
print("OK gui template")
