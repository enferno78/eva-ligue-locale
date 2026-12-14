"""Écran « Mois » : villes du mois, préparation, couleurs, clic droit, résumé gardé, revérification Liquipedia."""
import json
import os
import sys
import tempfile
import time

os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()  # réglages de test isolés
sys.path.insert(0, sys.argv[1])
import eva_ligue_locale as E

os.makedirs(E.DATA_DIR, exist_ok=True)
with open(E.CONFIG_PATH, "w", encoding="utf-8") as f:
    json.dump({"referents": {"metz": "@RefMetz"}, "preparation_automatique": False, "assistant_fait": True,
               "pause_auto_minutes": 0}, f)

DONE, PENDING = E.STATUS_FR["completed"], E.STATUS_FR["pending"]
MONTH_FR = {10: "OCTOBRE", 11: "NOVEMBRE", 12: "DECEMBRE"}


def lg(city, rid, tid, month, status):
    return {"source": "competitive", "id": tid, "name": f"{city} - {MONTH_FR[month]}", "region": city,
            "region_id": rid, "start": f"2026-{month:02d}-01", "end": f"2026-{month:02d}-28",
            "status": status, "season": "LL 2026 S3"}


CITIES = [
    {"id": "100", "name": "LILLE", "leagues": [lg("LILLE", "100", "13", 12, PENDING), lg("LILLE", "100", "12", 11, DONE),
                                               lg("LILLE", "100", "11", 10, DONE)]},
    {"id": "200", "name": "AMIENS", "leagues": [lg("AMIENS", "200", "22", 11, DONE), lg("AMIENS", "200", "21", 10, DONE)]},
    {"id": "300", "name": "METZ", "leagues": [lg("METZ", "300", "32", 11, PENDING)]},
    {"id": "400", "name": "UNNA", "leagues": [lg("UNNA", "400", "41", 10, DONE)]},
]
TEAMS = {"1": ["Alpha", "Bravo", "Charlie", "Delta", "Echo", "Up"], "2": ["Kilo", "Lima", "Mike", "Nova", "Up"]}
calls = []


def fake_raw(tid, with_maps=True, progress=None, source="competitive", with_region=True):
    calls.append((tid, with_maps, with_region))
    city = {"1": "LILLE", "2": "AMIENS"}[tid[0]]
    month = {"1": 10, "2": 11}[tid[1]]
    names = TEAMS[tid[0]] if month == 11 else list(reversed(TEAMS[tid[0]]))
    parts = [{"id": f"{tid}{i}", "name": n,
              "lineup": [] if n == "Mike" else [{"name": f"TAGx{n}{tid[0]}"}, {"name": f"{n}{tid[0]}b"}]}
             for i, n in enumerate(names)]
    groups = [{"id": f"g{tid}1", "name": "Groupe 1", "number": 1, "stage": {"id": "s1"}},
              {"id": f"g{tid}2", "name": "Groupe 2", "number": 2, "stage": {"id": "s1"}}]
    ranking = [{"ranking": {"group": {"id": f"g{tid}{1 if i < 4 else 2}"}}, "participant": p,
                "position": i % 4 + 1, "rank": i % 4 + 1, "properties": {"played": 3, "wins": 1}, "points": 3}
               for i, p in enumerate(parts)]
    status = "pending" if city == "LILLE" else "completed"  # Lille : un match passé sans score
    matches = [{"id": f"m{tid}", "group": {"id": f"g{tid}1"}, "stage": {"id": "s1"},
                "round": {"id": "r1", "number": 1, "name": "Round 1"}, "status": status, "number": 1,
                "scheduledDatetime": f"2026-{month:02d}-25T19:40:00+01:00",
                "settings": {"format": {"type": "best_of", "options": {"nb_match_sets": 3}}},
                "opponents": [{"number": 1, "participant": parts[0], "score": 2 if status == "completed" else None},
                              {"number": 2, "participant": parts[1], "score": 0 if status == "completed" else None}]}]
    return {"source": source, "tournament": {
        "id": tid, "name": f"{city} - {MONTH_FR[month]}", "circuitRegion": {"name": city, "id": "1"},
        "circuitSeason": {"name": "LL 2026 S3"}, "scheduledDateStart": f"2026-{month:02d}-25T18:00:00+01:00",
        "scheduledDateEnd": f"2026-{month:02d}-25T23:00:00+01:00", "country": "FR",
        "organization": f"EVA {city.title()}", "status": "completed"},
        "participants": parts, "stages": [{"id": "s1", "number": 1, "type": "group"}], "groups": groups,
        "ranking": ranking, "matches": matches, "match_details": {}, "region_leagues": []}


checked, published = [], {}
missing_names = {"Echo", "Nova"}


def fake_check(names, cfg=None, progress=None, use_cache=True):
    checked.append(sorted(names))
    return {n: (None if n in missing_names or ("(" in n and n not in created) else n) for n in names}


created = set()
E.fetch_raw = fake_raw
E.fetch_ll_cities = lambda: CITIES
E.check_teams_on_liquipedia = fake_check
E.lp_team_page_cities = lambda names, cfg=None, progress=None: {"up": {"lille"}}
E.lp_page_contents = lambda titles, cfg=None, progress=None: {
    t: published.get(t, "{{DISPLAYTITLE:Old}}\nold line" if t == "League_Local/2026/Amiens/November" else None)
    for t in titles}
opened = []
E.open_url = opened.append
infos = []
E.messagebox.showinfo = lambda *a, **k: infos.append(a)


def wait(cond, timeout=30):
    end = time.time() + timeout
    while not cond() and time.time() < end:
        app.update(); time.sleep(0.03)
    for _ in range(5):
        app.update(); time.sleep(0.02)


def rows():
    t = app.mv_tree
    return {t.set(i, "ville"): (t.set(i, "page"), t.set(i, "classement"), t.set(i, "modeles"), t.set(i, "p_page"),
                                t.set(i, "p_rank"), t.set(i, "statut"), t.item(i, "tags")[0]) for i in t.get_children()}


def iid_of(name):
    return [i for i in app.mv_tree.get_children() if app.mv_tree.set(i, "ville") == name][0]


app = E.App()
wait(lambda: bool(app.mv_tree.get_children()))
assert app.main_nb.tab(app.main_nb.select(), "text") == "Mois"
assert app.mv_month_var.get() == "November 2026 (3 villes)", app.mv_month_var.get()
assert list(app.mv_month_box["values"])[0] == "December 2026 (1 ville)"
r = rows()
print(r)
assert set(r) == {"Amiens", "Lille", "Metz", "Unna"}
assert r["Lille"][5] == "Pas encore préparée" and r["Lille"][6] == "idle"
assert r["Unna"][5] == "Incomplète : ligue du mois pas créée" and r["Unna"][6] == "bad"
assert not calls  # rien de chargé tant qu'on ne clique pas

# --- préparation du mois
app.mv_prepare()
assert app._batch is not None and str(app.mv_stop_btn["state"]) == "normal"
wait(lambda: app._batch is None)
r = rows()
print(r); print(app.mv_info_var.get())
assert r["Lille"][:5] == ("League_Local/2026/Lille/November", "League_Local/2026/Rankings/Lille/Split_3", "1 à créer", "à créer", "à créer")
assert r["Lille"][5] == "Incomplète : 1 info(s) manquante(s) – 1 modèle(s) à créer, page à créer, classement à créer", r["Lille"]
assert r["Amiens"][5] == "Incomplète : 2 info(s) manquante(s) – 2 modèle(s) à créer, page à mettre à jour, classement à créer", r["Amiens"]
assert r["Metz"][5] == "Incomplète : résultats pas entrés" and r["Unna"][5] == "Incomplète : ligue du mois pas créée"
assert all(v[6] == "bad" for v in r.values())
info = app.mv_info_var.get()
assert "November 2026 : 2 ville(s) préparée(s) sur 3." in info and "4 ville(s) incomplète(s)" in info
assert "Sur Liquipedia : 3 page(s) à créer, 1 à mettre à jour, 0 déjà à jour." in info
assert "3 modèle(s) d'équipe à créer" in info and "1 équipe(s) au même nom" in info
assert ("22", True, False) in calls and ("21", False, False) in calls and ("12", True, False) in calls
assert ("11", False, False) in calls and len(calls) == 4
assert float(app.mv_progress["value"]) == 3.0
cfg_saved = json.load(open(E.CONFIG_PATH, encoding="utf-8"))
assert cfg_saved["equipes_par_ville"] == {"AMIENS": {"Up": "Up (Amiens)"}}
label = "2026-11"
ares = app.mv_results[label]["22"]
assert "|{{Opponent|Up (Amiens)\n" in ares["text"] and ares["renamed"] == {"Up": "Up (Amiens)"}

# --- clic droit
lille, amiens, metz = iid_of("Lille"), iid_of("Amiens"), iid_of("Metz")
menu = app._mv_build_menu(amiens)
labels = [menu.entrycget(i, "label") for i in range(menu.index("end") + 1) if menu.type(i) == "command"]
print(labels)
assert labels[:5] == ["Copier et ouvrir la page", "Copier et ouvrir le classement", "Copier la page",
                      "Copier le classement", "Voir les différences avec Liquipedia"]
assert "Créer les modèles d'équipe (2)…" in labels and "Copier le message au référent" in labels
assert "Recharger cette ville" in labels and "Ouvrir la ligue sur le site EVA" in labels
mlabels = [app._mv_build_menu(metz).entrycget(i, "label") for i in range(app._mv_build_menu(metz).index("end") + 1)
           if app._mv_build_menu(metz).type(i) == "command"]
assert "Copier et ouvrir la page" not in mlabels and "Copier le message au référent" in mlabels

app.mv_tree.selection_set(lille); app.update()
app.mv_open("rank")
assert app.clipboard_get() == app.mv_results[label]["12"]["rank_text"]
assert opened[-1] == "https://liquipedia.net/eva/index.php?title=League_Local/2026/Rankings/Lille/Split_3&action=edit&evall=1"
app.mv_tree.focus_set(); app.update(); app.mv_tree.event_generate("<Return>"); app.update()
assert opened[-1].endswith("title=League_Local/2026/Lille/November&action=edit&evall=1")
details = app.mv_details.get("1.0", "end")
assert "1 match sans score (Division 1)" in details and "Modèles d'équipe à créer : Echo" in details
app.mv_copy_message()
assert app.clipboard_get().startswith("Salut,\n\nPour la page Liquipedia de la ligue locale de Lille (novembre 2026)")
app.mv_copy_all_messages()
allmsg = app.clipboard_get()
assert allmsg.count("=== ") == 4 and "=== METZ ===\nSalut @RefMetz," in allmsg and "d'Amiens (novembre 2026)" in allmsg

app.mv_tree.selection_set(amiens); app.update()
before = set(app.winfo_children())
app.mv_diff(); app.update()
dwin = [w for w in app.winfo_children() if w not in before][0]
dtxt = [w for w in dwin.winfo_children() if w.winfo_class() == "Text"][0].get("1.0", "end")
assert "-old line" in dtxt and "+{{DISPLAYTITLE:Amiens League - November}}" in dtxt
dwin.destroy()

before = set(app.winfo_children())
twin = app._show_templates(label); app.update()
ttree = [w for w in twin.winfo_children() if w.winfo_class() == "Treeview"][0]
trows = [ttree.item(i, "values") for i in ttree.get_children()]
assert trows == [("Echo", "echo", "", "ECH", "Lille"), ("Nova", "nova", "", "NOV", "Amiens"),
                 ("Up (Amiens)", "up (amiens)", "Up", "UP", "Amiens")], trows
twin.destroy()
twin = app._show_templates(label, "AMIENS"); app.update()
ttree = [w for w in twin.winfo_children() if w.winfo_class() == "Treeview"][0]
assert [ttree.item(i, "values")[0] for i in ttree.get_children()] == ["Nova", "Up (Amiens)"]
twin.destroy()

# --- après publication : « Revérifier sur Liquipedia » coche les cases (aucune requête au site EVA)
published["League_Local/2026/Lille/November"] = app.mv_results[label]["12"]["text"] + "\n"
created.add("Up (Amiens)")
missing_names.discard("Echo")
n_calls = len(calls)
app.mv_recheck_liquipedia()
wait(lambda: app._batch is None)
r = rows()
print(r["Lille"])
assert r["Lille"][2:5] == ("✓ OK", "✓ OK", "à créer") and len(calls) == n_calls
assert r["Amiens"][2] == "1 à créer"

# --- le résumé est gardé : au prochain lancement, les statuts sont là sans rien recharger
saved = json.load(open(E.STATE_PATH, encoding="utf-8"))
assert saved["mois"]["2026-11"]["12"]["pub_page"] == "à jour" and saved["mois"]["2026-11"]["22"]["missing"] == ["Nova"]
app.destroy()
calls.clear()
app = E.App()
wait(lambda: bool(app.mv_tree.get_children()))
r = rows()
print(r)
assert r["Lille"][:5] == ("League_Local/2026/Lille/November", "League_Local/2026/Rankings/Lille/Split_3", "✓ OK", "✓ OK", "à créer")
assert r["Amiens"][5].startswith("Incomplète : 2 info(s) manquante(s)") and not calls
app.mv_tree.selection_set(iid_of("Lille")); app.update()
assert "prépare le mois" in app.mv_details.get("1.0", "end")

# --- recharger une seule ville (clic droit)
app.mv_prepare(only=[iid_of("Lille")])
wait(lambda: app._batch is None)
assert [c[0] for c in calls] == ["12", "11"], calls
assert app.mv_results["2026-11"].keys() == {"12"}

# --- arrêter pendant la pause entre deux villes
E.save_setting("pause_auto_minutes", 10)
calls.clear()
app.mv_prepare()
wait(lambda: len(calls) >= 2, 10)
app.mv_stop()
wait(lambda: app._batch is None, 15)
assert app.mv_info_var.get().startswith("Arrêté."), app.mv_info_var.get()
assert all(c[0][0] == "2" for c in calls), calls

# --- erreur imprévue : l'écran ne reste pas bloqué
E.save_setting("pause_auto_minutes", 0)
E.resolve_homonyms = lambda *a, **k: {}["boom"]
app.mv_prepare()
wait(lambda: app._batch is None)
assert app.mv_info_var.get().startswith("Erreur inattendue") and str(app.mv_prepare_btn["state"]) == "normal"
app.destroy()
print("OK gui month")
