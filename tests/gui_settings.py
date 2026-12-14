"""Fenêtre des réglages et assistant du premier lancement."""
import json, os, sys, tempfile, time
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()  # réglages de test isolés
sys.path.insert(0, sys.argv[1])
import eva_ligue_locale as E
from tkinter import messagebox

errors = []
messagebox.showerror = lambda title, msg, **kw: errors.append(msg)
E.fetch_ll_cities = lambda: [{"id": "1", "name": "LILLE", "leagues": []}, {"id": "2", "name": "AMIENS", "leagues": []}]


def wait(cond, timeout=10):
    end = time.time() + timeout
    while not cond() and time.time() < end:
        app.update(); time.sleep(0.03)
    for _ in range(5):
        app.update(); time.sleep(0.02)


def toplevels(title):
    return [w for w in app.winfo_children() if isinstance(w, E.tk.Toplevel) and w.winfo_exists() and w.title() == title]


# 1) premier lancement : l'assistant s'ouvre tout seul
app = E.App()
wait(lambda: bool(app.cities) and bool(toplevels("Bienvenue dans EVA Ligue Locale")))
win = toplevels("Bienvenue dans EVA Ligue Locale")[0]
assert win.next_btn.cget("text") == "Suivant"
rows = win.refs.get_rows()
assert [r[0] for r in rows] == ["AMIENS", "LILLE"], rows
tree, vars_ = win.refs.tree, win.refs.vars
lille = [i for i in tree.get_children() if tree.item(i, "values")[0] == "LILLE"][0]
tree.selection_set(lille); app.update()
assert vars_[0].get() == "LILLE"
vars_[1].set("@Referent<Lille>")
win.next_btn.invoke(); win.next_btn.invoke()
assert win.next_btn.cget("text") == "Terminer"
win.next_btn.invoke(); app.update()
assert not win.winfo_exists()
cfg = E.load_config()
assert cfg["assistant_fait"] is True and cfg["referents"]["LILLE"] == "@Referent<Lille>", cfg["referents"]
assert app.auto_var.get() is True
app.destroy()

# 2) au lancement suivant : plus d'assistant
app = E.App()
wait(lambda: bool(app.cities), timeout=5)
wait(lambda: False, timeout=1.2)
assert not toplevels("Bienvenue dans EVA Ligue Locale")

# 3) fenêtre des réglages
cfg_file = json.load(open(E.CONFIG_PATH, encoding="utf-8"))
cfg_file["referents"]["amiens"] = "@RefAmiens"          # ancien réglage en minuscules
json.dump(cfg_file, open(E.CONFIG_PATH, "w", encoding="utf-8"))
win = app.open_settings()
app.update()
villes = win.tables["villes"]
names = [r[0] for r in villes.get_rows()]
assert names == ["AMIENS", "LILLE", "MARSEILLE"], names   # « amiens » et « AMIENS » : une seule ligne
assert villes.get_rows()[0][3] == "@RefAmiens"
# supprimer la série par défaut de Marseille : elle ne doit pas revenir
marseille = [i for i in villes.tree.get_children() if villes.tree.item(i, "values")[0] == "MARSEILLE"][0]
villes.tree.selection_set(marseille); app.update()
villes.delete(); app.update()
row = [i for i in villes.tree.get_children() if villes.tree.item(i, "values")[0] == "LILLE"][0]
assert villes.tree.item(row, "values")[3] == "@Referent<Lille>"
villes.tree.selection_set(row); app.update()
villes.vars[1].set("Lille"); villes.vars[2].set("Chti")
assert villes.tree.item(row, "values")[1:3] == ("Lille", "Chti")   # pris en compte sans bouton
equipes = win.tables["equipes"]
add_btn = [w for f in equipes.winfo_children() for w in f.winfo_children()
           if isinstance(w, E.ttk.Button) and w.cget("text") == "Ajouter une ligne"][0]
add_btn.invoke(); app.update()
for v, val in zip(equipes.vars, ("Les Loups", "AMIENS", "Les Loups (Amiens)")):
    v.set(val)
equipes.add(); app.update()                  # ligne vide ajoutée puis laissée vide : ignorée
assert len(equipes.get_rows()) == 1
# choisir une autre ligne ne change pas la précédente
other = [i for i in villes.tree.get_children() if villes.tree.item(i, "values")[0] == "AMIENS"][0]
villes.tree.selection_set(other); app.update()
assert villes.vars[0].get() == "AMIENS" and villes.tree.item(row, "values")[1] == "Lille"
out = win.collect()
assert out["villes"]["LILLE"] == "Lille" and out["series"]["LILLE"] == "Chti", out["villes"]
assert out["referents"]["LILLE"] == "@Referent<Lille>"
assert out["equipes_par_ville"] == {"AMIENS": {"Les Loups": "Les Loups (Amiens)"}}, out["equipes_par_ville"]
assert out["points"] and out["mois_par_split"], (out["points"], out["mois_par_split"])

# une heure invalide : message d'erreur, rien n'est enregistré
general = win.winfo_children()[0].winfo_children()[0]
entries = [w for w in general.winfo_children() if isinstance(w, E.ttk.Entry)]
before = open(E.CONFIG_PATH, encoding="utf-8").read()
entries[2].delete(0, "end"); entries[2].insert(0, "19h40")
win.save(); app.update()
assert errors and "19:40" in errors[-1], errors
assert open(E.CONFIG_PATH, encoding="utf-8").read() == before and win.winfo_exists()

entries[2].delete(0, "end"); entries[2].insert(0, "19:40")
win.save(); app.update()
assert not win.winfo_exists()
saved = json.load(open(E.CONFIG_PATH, encoding="utf-8"))
assert saved["heure_matchs"] == "19:40" and saved["villes"]["LILLE"] == "Lille" and saved["series"]["LILLE"] == "Chti"
assert saved["equipes_par_ville"]["AMIENS"]["Les Loups"] == "Les Loups (Amiens)"
assert saved["assistant_fait"] is True                       # les autres réglages sont gardés
assert saved["referents"] == {"AMIENS": "@RefAmiens", "LILLE": "@Referent<Lille>"}, saved["referents"]
assert saved["series"]["MARSEILLE"] == "" and saved["maps"]["cliff"] == "The Cliff"
cfg = E.load_config()
assert E.team_lp_name(cfg, "Les Loups", "AMIENS") == "Les Loups (Amiens)"
assert not E.lookup(cfg["series"], "MARSEILLE") and E.lookup(cfg["series"], "LILLE") == "Chti"
win = app.open_settings(); app.update()                      # la ligne supprimée ne réapparaît pas
assert [r[0] for r in win.tables["villes"].get_rows()] == ["AMIENS", "LILLE"]
win.save(); app.update()
assert json.load(open(E.CONFIG_PATH, encoding="utf-8"))["series"]["MARSEILLE"] == ""
win.destroy()
assert app.status_var.get() == "Réglages enregistrés."

# fichier de réglages cassé : message en français
open(E.CONFIG_PATH, "w", encoding="utf-8").write("{pas du json")
try:
    E.load_config()
    raise SystemExit("ConfigError attendue")
except E.ConfigError as e:
    assert "n'est pas valide" in str(e), e
app.destroy()
print("OK gui settings")
