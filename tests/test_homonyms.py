"""Homonymes : même nom dans plusieurs villes -> « Nom (Ville) »."""
import copy, json, os, sys, tempfile
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()  # réglages de test isolés
sys.path.insert(0, sys.argv[1])
import eva_ligue_locale as E

# rosters différents -> homonyme ; même roster (même équipe dans 2 salles) -> pas homonyme
r = {"LILLE": {"Up": {"A", "B"}, "Titans": {"X", "Y", "Z"}}, "AMIENS": {"UP": {"C", "D"}, "Titans": {"x", "y"}},
     "METZ": {"Solo": {"S"}}}
assert E.find_homonyms(r) == {"up": ["AMIENS", "LILLE"]}, E.find_homonyms(r)
assert [E.short_name_suggestion(n) for n in ("Up", "Revengers", "Warthox Lille", "French Special Force", "Up (Amiens)")] \
    == ["UP", "REV", "WL", "FSF", "UP"]

cfg = copy.deepcopy(E.DEFAULT_CONFIG)
cfg["equipes"]["Kilo"] = "Kilo Esport"
cfg["equipes_par_ville"] = {"amiens": {"up": "Up (Amiens)"}}
assert E.team_lp_name(cfg, "Up", "AMIENS") == "Up (Amiens)" and E.team_lp_name(cfg, "Up", "LILLE") == "Up"
assert E.team_lp_name(cfg, "Kilo", "LILLE") == "Kilo Esport" and E.team_lp_name(cfg, "Nova", "") == "Nova"


def res(region, display, teams):
    model = {"info": {"region_raw": region}, "teams": [{"name": n, "players": p} for n, p in teams.items()],
             "divisions": []}
    return {"region": region, "city_display": display, "months": [{"model": model}], "teams": {}}


results = [res("LILLE", "Lille", {"Up": ["TAGxa", "b"], "Echo": ["e"]}),
           res("AMIENS", "Amiens", {"Up": ["c", "d"], "Kilo": ["k"]}),
           res("METZ", "Metz", {"Up": ["m", "n"], "Kilo": ["k2"]})]
cfg = copy.deepcopy(E.DEFAULT_CONFIG)
# modèle « Up » inexistant : les 3 villes ont leur nom
m, notes = E.resolve_homonyms(results, cfg, check=lambda n, c, p: {x: None for x in n},
                              page_cities=lambda *a: {})
assert m == {"LILLE": {"Up": "Up (Lille)"}, "AMIENS": {"Up": "Up (Amiens)", "Kilo": "Kilo (Amiens)"},
             "METZ": {"Up": "Up (Metz)", "Kilo": "Kilo (Metz)"}} and not notes, m
# modèle « Up » existant, page Liquipedia à Amiens : Amiens garde « Up »
m, notes = E.resolve_homonyms(results, cfg, check=lambda n, c, p: {x: x for x in n},
                              page_cities=lambda names, c, p: {"up": {"amiens"}})
assert m["LILLE"] == {"Up": "Up (Lille)"} and m["METZ"]["Up"] == "Up (Metz)" and "Up" not in m["AMIENS"], m
assert "« Up » : le modèle existant est celui d'Amiens" in notes[-1], notes
# modèle existant mais ville inconnue : tout le monde renommé + remarque à vérifier
m, notes = E.resolve_homonyms(results, cfg, check=lambda n, c, p: {x: x for x in n}, page_cities=lambda *a: {})
assert len(m) == 3 and all("vérifie à quelle ville" in n for n in notes)
# nom déjà choisi dans les réglages : on n'y touche pas
cfg["equipes"]["Kilo"] = "Kilo Esport"
m, _ = E.resolve_homonyms(results, cfg, check=lambda n, c, p: {x: None for x in n}, page_cities=lambda *a: {})
assert all("Kilo" not in t for t in m.values())

# enregistrement dans les réglages (le reste du fichier est gardé)
os.makedirs(E.DATA_DIR, exist_ok=True)
json.dump({"referents": {"LILLE": "@A"}, "equipes_par_ville": {"LILLE": {"Old": "Old (Lille)"}}},
          open(E.CONFIG_PATH, "w", encoding="utf-8"))
E.save_city_team_mappings({"LILLE": {"Up": "Up (Lille)"}, "METZ": {"Up": "Up (Metz)"}})
d = json.load(open(E.CONFIG_PATH, encoding="utf-8"))
assert d["equipes_par_ville"] == {"LILLE": {"Old": "Old (Lille)", "Up": "Up (Lille)"}, "METZ": {"Up": "Up (Metz)"}}
assert d["referents"] == {"LILLE": "@A"}
loaded = E.load_config()
assert E.team_lp_name(loaded, "up", "metz") == "Up (Metz)"

# valeurs pour Special:TeamTemplate
results[0]["teams"] = {"Up": "Up (Lille)", "Echo": "Echo"}
t = E.templates_to_create(["Up (Lille)", "Echo"], results, {"LILLE": {"Up": "Up (Lille)"}})
assert t == [{"name": "Echo", "template": "echo", "bracket": "", "short": "ECH", "city": "Lille"},
             {"name": "Up (Lille)", "template": "up (lille)", "bracket": "Up", "short": "UP", "city": "Lille"}], t
print("OK homonyms")
