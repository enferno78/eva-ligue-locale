"""Infos manquantes : rien à signaler quand la salle a tout rempli."""
import os, sys, tempfile
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()  # réglages de test isolés
sys.path.insert(0, sys.argv[1])
import eva_ligue_locale as E

side = lambda i, sc, ff=False: {"id": i, "name": i, "score": sc, "forfeit": ff}
m_ok = {"status": "completed", "day": "2026-11-25", "sides": [side("a", 2), side("b", 0)], "maps": [{"map": "x"}]}
m_ff = {"status": "completed", "day": "2026-11-25", "sides": [side("a", None, True), side("b", None)], "maps": []}
m_future = {"status": "pending", "day": "2026-12-20", "sides": [side("a", None), side("b", None)], "maps": []}
model = {"info": {"status": E.STATUS_FR["completed"], "end_iso": "2026-11-25"},
         "teams": [{"name": "a", "players": ["p"]}, {"name": "b", "players": ["q"]}],
         "divisions": [{"label": "Division 1", "rounds": [{"matches": [m_ok, m_ff, m_future]}],
                        "standings": [{"team_id": "a", "played": 2}, {"team_id": "b", "played": 2}]}]}
lg = {"status": E.STATUS_FR["completed"], "end": "2026-11-25"}
assert E.data_issues(lg, model, True, "2026-12-07") == [], E.data_issues(lg, model, True, "2026-12-07")
# classement à zéro alors que des matchs sont joués ; ligue pas marquée terminée
model["divisions"][0]["standings"] = [{"team_id": "a", "played": 0}, {"team_id": "b", "played": None}]
model["info"]["status"] = E.STATUS_FR["running"]
out = E.data_issues(dict(lg, status=E.STATUS_FR["running"]), model, True, "2026-12-07")
print(out)
assert out[0].startswith("la ligue est passée mais elle est encore « En cours »")
assert "le classement de la Division 1 n'est pas à jour (aucun match compté)" in out
# sans « Détail des maps », pas de remarque sur les maps
m_ok["maps"] = []
assert not any("maps" in x for x in E.data_issues(lg, model, False, "2026-12-07"))
print("OK issues")
