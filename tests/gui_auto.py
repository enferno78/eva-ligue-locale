"""Préparation automatique au démarrage, enregistrement dans un dossier, revérification quotidienne cachée."""
import json, os, sys, tempfile, time
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()  # réglages de test isolés
sys.path.insert(0, sys.argv[1])
import eva_ligue_locale as E

out_dir = tempfile.mkdtemp()
os.makedirs(E.DATA_DIR, exist_ok=True)
json.dump({"preparation_automatique": True, "pause_auto_minutes": 0, "dossier_pages": out_dir, "assistant_fait": True},
          open(E.CONFIG_PATH, "w", encoding="utf-8"))
DONE = E.STATUS_FR["completed"]


def lg(city, tid, month):
    return {"source": "competitive", "id": tid, "name": f"{city} - {'NOVEMBRE' if month == 11 else 'OCTOBRE'}",
            "region": city, "region_id": "1", "start": f"2026-{month:02d}-01", "end": f"2026-{month:02d}-25",
            "status": DONE, "season": "S3"}


CITIES = [{"id": "1", "name": "LILLE", "leagues": [lg("LILLE", "12", 11)]},
          {"id": "2", "name": "AMIENS", "leagues": [lg("AMIENS", "22", 11)]}]
amiens_fixed = [False]
prepared_calls = []


def fake_prepare(city, league, cfg, with_maps=True, progress=None):
    prepared_calls.append(city["name"])
    players = ["p"] if (city["name"] != "AMIENS" or amiens_fixed[0]) else []
    model = {"info": {"status": DONE, "end_iso": "2026-11-25", "region_raw": city["name"]},
             "teams": [{"name": f"T{city['name']}", "players": players}], "divisions": []}
    name = city["name"].title()
    return {"city": city["name"], "league": league, "page": f"League_Local/2026/{name}/November", "text": "{{DISPLAYTITLE:x}}",
            "notes": [], "rank_page": f"League_Local/2026/Rankings/{name}/Split_3", "rank_text": "{{DISPLAYTITLE:y}}",
            "rank_notes": [], "teams": {f"T{city['name']}": f"T{city['name']}"}, "model": model, "url": "",
            "months": [{"league": league, "model": model}], "region": city["name"], "region_id": city["id"],
            "city_display": name}


E.fetch_ll_cities = lambda: CITIES
E.prepare_city_pages = fake_prepare
E.check_teams_on_liquipedia = lambda names, cfg=None, progress=None, use_cache=True: {n: n for n in names}
E.lp_page_contents = lambda titles, cfg=None, progress=None: {t: None for t in titles}
E.auto_month_to_prepare = (lambda real: lambda cities, prepared, today=None:
                           real(cities, prepared, E.datetime(2026, 12, 7).date()))(E.auto_month_to_prepare)
flashed = []
E.flash_window = flashed.append


def wait(cond, timeout=20):
    end = time.time() + timeout
    while not cond() and time.time() < end:
        app.update(); time.sleep(0.03)
    for _ in range(5):
        app.update(); time.sleep(0.02)


modes = []
_orig_run = E.App._run_month
def _spy(self, key, targets, missing, pause_s, with_maps, mode=None, before=()):
    modes.append(mode)
    return _orig_run(self, key, targets, missing, pause_s, with_maps, mode=mode, before=before)
E.App._run_month = _spy

app = E.App()
wait(lambda: bool(app.cities))
wait(lambda: False, timeout=0.5)
assert app._batch is None and not prepared_calls              # au lancement : aucune analyse des salles
assert "prochaine vérification dans 30 min" in app.city_info_var.get(), app.city_info_var.get()
app.load_cities()                                             # vérification suivante (toutes les 30 min)
wait(lambda: bool(modes) and app._batch is None)              # novembre se prépare tout seul
assert modes == ["auto"], modes
assert sorted(prepared_calls) == ["AMIENS", "LILLE"], prepared_calls
auto = app.follow_state["auto"]
assert auto["prepared"] == ["2026-11"] and auto["incomplete"] == {"2026-11": ["AMIENS"]}, auto
assert flashed and app.mv_info_var.get().startswith("Préparation automatique : November 2026"), app.mv_info_var.get()
assert app.main_nb.tab(app.main_nb.select(), "text") == "Mois" and app.mv_label() == "2026-11"
files = sorted(os.listdir(os.path.join(out_dir, "2026-11")))
assert len(files) == 4 and "League_Local_2026_Lille_November.txt" in files, files
saved = json.load(open(E.STATE_PATH, encoding="utf-8"))
assert saved["auto"]["prepared"] == ["2026-11"] and "2026-11" in saved["mois"]

# deuxième passage : rien à préparer (mois déjà fait), revérification pas encore due
prepared_calls.clear()
app._auto_tasks(); app.update()
assert app._batch is None and not prepared_calls

# revérification quotidienne : Amiens n'a rien corrigé -> rien ne s'affiche
app.follow_state["auto"]["last_recheck"] = 0
flashed.clear()
info_before = app.mv_info_var.get()
modes.clear()
app._auto_tasks()
wait(lambda: app._batch is None)
assert modes == ["recheck"], modes
assert prepared_calls == ["AMIENS"] and not flashed and app.follow_state["auto"]["incomplete"]["2026-11"] == ["AMIENS"]
assert app.follow_state["auto"]["last_recheck"] > 0 and "salle(s) ont mis leurs infos" not in app.mv_info_var.get()

# le lendemain, Amiens a corrigé -> alerte et message
amiens_fixed[0] = True
app.follow_state["auto"]["last_recheck"] = 0
app._auto_tasks()
wait(lambda: app._batch is None)
assert flashed and "1 salle(s) ont mis leurs infos à jour : Amiens" in app.mv_info_var.get(), app.mv_info_var.get()
assert app.follow_state["auto"]["incomplete"]["2026-11"] == []
amiens_row = [i for i in app.mv_tree.get_children() if app.mv_tree.set(i, "ville") == "Amiens"][0]
assert not app.mv_tree.set(amiens_row, "statut").startswith("Incomplète")

# case « Préparation automatique » décochée : plus rien d'automatique, réglage enregistré
app.auto_var.set(False); app._toggle_auto()
assert json.load(open(E.CONFIG_PATH, encoding="utf-8"))["preparation_automatique"] is False
app.follow_state["auto"]["prepared"] = []
modes.clear()
app._auto_tasks()
assert app._batch is None and not modes
app.destroy()
print("OK gui auto")
