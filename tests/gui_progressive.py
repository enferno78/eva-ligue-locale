"""Chargement en deux temps : la ligue s'affiche, puis les maps ; barre de progression ; pas de requête inutile."""
import os, sys, tempfile, time
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()  # réglages de test isolés
sys.path.insert(0, sys.argv[1])
import eva_ligue_locale as E
E.DEFAULT_CONFIG["assistant_fait"] = True
E.REQUEST_INTERVAL = 0.01
E.fetch_ll_cities = lambda: []
calls = []
P = [{"id": "11", "name": "Alpha", "lineup": [{"name": "a1"}]}, {"id": "12", "name": "Bravo", "lineup": [{"name": "b1"}]}]


def fake(path, params=None, source=None):
    calls.append(path)
    if path == "/tournaments/9":
        return {"id": "9", "name": "LILLE - NOVEMBRE", "status": "completed", "circuitRegion": {"id": "77", "name": "LILLE"},
                "scheduledDateStart": "2026-11-25T18:00:00+01:00", "scheduledDateEnd": "2026-11-25T23:00:00+01:00",
                "settings": {"discipline": {"map": {"cliff": {"label": "The Cliff"}}}}}
    if path == "/participants":
        return {"items": P, "range": {"total": 2}}
    if path == "/stages":
        return {"items": [{"id": "5", "number": 1, "type": "group"}], "range": {"total": 1}}
    if path == "/groups":
        return {"items": [{"id": "g", "name": "Groupe 1", "number": 1, "stage": {"id": "5"}}], "range": {"total": 1}}
    if path == "/ranking-items":
        return {"items": [{"ranking": {"group": {"id": "g"}}, "participant": p, "position": i + 1, "rank": i + 1,
                           "properties": {"played": 1}} for i, p in enumerate(P)], "range": {"total": 2}}
    if path == "/matches":
        return {"items": [{"id": "501", "status": "completed", "group": {"id": "g"}, "stage": {"id": "5"},
                           "round": {"id": "r", "number": 1, "name": "Round 1"}, "number": 1,
                           "scheduledDatetime": "2026-11-25T19:40:00+01:00",
                           "opponents": [{"number": 1, "participant": P[0], "score": 2},
                                         {"number": 2, "participant": P[1], "score": 0}]}], "range": {"total": 1}}
    if path == "/matches/501":
        time.sleep(0.6)
        return {"matchSets": [{"number": 1, "properties": {"map": "cliff"},
                               "opponents": [{"number": 1, "score": 100}, {"number": 2, "score": 20}]}]}
    raise AssertionError(f"requête inattendue {path}")


E._api_get_once = fake
app = E.App(); app.update()
app.cities = {"LILLE": {"id": "77", "name": "LILLE", "leagues": [
    {"source": "competitive", "id": "9", "name": "LILLE - NOVEMBRE", "start": "2026-11-25", "end": "2026-11-25",
     "status": "Terminé", "season": "S3"},
    {"source": "competitive", "id": "8", "name": "LILLE - OCTOBRE", "start": "2026-10-28", "end": "2026-10-28",
     "status": "Terminé", "season": "S3"}]}}
shows = []
orig_show = app.show
app.show = lambda model, partial=False: (shows.append((partial, model["info"]["maps_loaded"])), orig_show(model, partial))
app.maps_var.set(True)
app.id_var.set("https://competitive.eva.gg/fr/tournaments/9/")
app.load()
seen_partial = seen_bar = False
end = time.time() + 15
while (app.loading or not shows) and time.time() < end:
    app.update(); time.sleep(0.03)
    if shows and shows[-1][0]:
        seen_partial = True
        seen_bar = seen_bar or bool(app.progress.winfo_ismapped())
for _ in range(10):
    app.update(); time.sleep(0.02)
print(shows, calls)
assert shows == [(True, False), (False, True)], shows
assert seen_partial and seen_bar
assert "/tournaments" not in calls, calls            # mois de la salle déjà connus : pas de requête
assert calls.count("/matches/501") == 1
assert not app.loading and not app.progress.winfo_ismapped() and str(app.load_btn["state"]) == "normal"
assert "|map=The Cliff|winner=1" in app.wiki_text
assert app.month_box["values"][1:] == ("October", "November")
assert "requêtes envoyées au site" in app.status_var.get()
# « Compare with Liquipedia » : lecture de la page publiée, fenêtre des différences
E.lp_page_contents = lambda titles, cfg=None, progress=None: {t: "{{DISPLAYTITLE:Ancien}}" for t in titles}
before = set(app.winfo_children())
app.compare_wiki()
end = time.time() + 10
while not (set(app.winfo_children()) - before) and time.time() < end:
    app.update(); time.sleep(0.03)
win = list(set(app.winfo_children()) - before)[0]
txt = [w for w in win.winfo_children() if w.winfo_class() == "Text"][0].get("1.0", "end")
assert "à mettre à jour" in txt and "-{{DISPLAYTITLE:Ancien}}" in txt, txt[:300]
assert "à mettre à jour sur Liquipedia" in app.status_var.get() and not app.progress.winfo_ismapped()
app.destroy()
print("OK progressive")
