"""Préparation automatique : quel mois, et quand."""
import json, os, sys, tempfile
from datetime import date
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()  # réglages de test isolés
sys.path.insert(0, sys.argv[1])
import eva_ligue_locale as E

DONE, PENDING, RUN = E.STATUS_FR["completed"], E.STATUS_FR["pending"], E.STATUS_FR["running"]
NAMES = {9: "SEPTEMBRE", 10: "OCTOBRE", 11: "NOVEMBRE", 12: "DECEMBRE", 1: "JANVIER"}


def lg(month, status, year=2026):
    return {"id": f"{year}{month}", "name": f"X - {NAMES[month]}", "start": f"{year}-{month:02d}-05",
            "end": f"{year}-{month:02d}-25", "status": status}


cities = [{"name": "LILLE", "leagues": [lg(12, PENDING), lg(11, DONE), lg(10, DONE)]},
          {"name": "AMIENS", "leagues": [lg(12, PENDING), lg(11, DONE), lg(10, DONE)]}]
f = E.auto_month_to_prepare
assert f(cities, [], date(2026, 12, 7)) == (2026, 11)                 # novembre fini, décembre pas encore
assert f(cities, ["2026-11"], date(2026, 12, 7)) is None              # jamais deux fois
assert f(cities, ["2026-12"], date(2026, 12, 7)) is None              # jamais plus ancien que le dernier
# une salle n'a pas mis « Terminé » : on attend 2 jours après la fin du mois
cities[1]["leagues"][1] = lg(11, RUN)
assert f(cities, ["2026-10"], date(2026, 11, 29)) is None
assert f(cities, ["2026-10"], date(2026, 12, 1)) is None
assert f(cities, ["2026-10"], date(2026, 12, 2)) == (2026, 11)
assert f(cities, [], date(2026, 11, 29)) == (2026, 10)                # 1re fois : le mois précédent, terminé
# toutes les ligues du mois en cours terminées avant la fin du mois
cities2 = [{"name": "LILLE", "leagues": [lg(12, DONE), lg(11, DONE)]}]
assert f(cities2, ["2026-11"], date(2026, 12, 20)) == (2026, 12)
# changement d'année
cities3 = [{"name": "LILLE", "leagues": [lg(1, PENDING, 2027), lg(12, DONE)]}]
assert f(cities3, ["2026-11"], date(2027, 1, 3)) == (2026, 12)
# vieux mois jamais préparés : ignorés
cities4 = [{"name": "LILLE", "leagues": [lg(9, DONE)]}]
assert f(cities4, [], date(2026, 12, 7)) is None
print("OK mois")

# suivi « auto » nettoyé
st = E.auto_state({"auto": {"prepared": ["2026-11", "x", 3], "incomplete": {"2026-11": ["AMIENS", 4], "bad": []},
                            "last_recheck": "hier"}})
assert st == {"prepared": ["2026-11"], "incomplete": {"2026-11": ["AMIENS"]}, "last_recheck": 0.0}, st
assert E.auto_state({}) == {"prepared": [], "incomplete": {}, "last_recheck": 0.0}

# un réglage changé sans toucher aux autres
os.makedirs(E.DATA_DIR, exist_ok=True)
json.dump({"referents": {"A": "@a"}}, open(E.CONFIG_PATH, "w", encoding="utf-8"))
E.save_setting("preparation_automatique", False)
d = json.load(open(E.CONFIG_PATH, encoding="utf-8"))
assert d == {"referents": {"A": "@a"}, "preparation_automatique": False}
assert E.load_config()["preparation_automatique"] is False and E.load_config()["pause_auto_minutes"] == 2

# script Chrome : n'agit que sur les pages ouvertes par le programme, ne publie jamais
us = E.USERSCRIPT
assert "// @match        https://liquipedia.net/eva/*" in us and "params.get('evall') !== '1'" in us
assert "wpSave" not in us and ".submit(" not in us and "wpCreateOverwrite" not in us
assert "evall=1" in E.LIQUIPEDIA_EDIT_URL and "evall=1" in E.TEAM_TEMPLATE_URL
print("OK auto")
