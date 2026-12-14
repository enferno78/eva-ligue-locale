"""Page de classement d'un split (format des pages League_Local/…/Rankings de Liquipedia EVA)."""
import copy
import os, sys, tempfile
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()  # réglages de test isolés

sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else ".")
import eva_ligue_locale as E

cfg = copy.deepcopy(E.DEFAULT_CONFIG)
cfg["equipes"]["warthox lille"] = "Warthox Lille"


def info(name, start):
    return {"region_raw": "LILLE", "organization_raw": "EVA Lille", "start_iso": start, "season": "LL S3",
            "country_code": "FR", "online": False, "name": name}


def model(name, start, divs, players):
    teams = [{"name": t, "players": players.get(t, [])} for d in divs for t in d]
    divisions = [{"label": f"Division {i}", "rounds": [],
                  "standings": [{"team": t, "team_id": f"{i}{j}"} for j, t in enumerate(d)]}
                 for i, d in enumerate(divs, 1)]
    return {"info": info(name, start), "teams": teams, "divisions": divisions}


players = {"warthox lille": ["WTXxEtienne", "Kyrian"], "SecRed": ["niko"], "Aether": ["AZUNA"]}
oct_ = model("LILLE - OCTOBRE", "2026-10-28",
             [["warthox lille", "SecRed", "Radiance", "Pikon Bagarre"],
              ["WeSyn Rocket", "Aether", "Northclaim D", "TITANS"], ["SecBlue", "Morning Kings"]], players)
nov = model("LILLE - NOVEMBRE", "2026-11-25",
            [["warthox lille", "SecBlue", "Pikon Bagarre", "WeSyn Rocket"],
             ["SecRed", "Aether", "Radiance", "Northclaim D"], ["Morning Kings", "TITANS"]],
            dict(players, **{"warthox lille": ["WTXxEtienne", "HL"]}))
done = E.STATUS_FR["completed"]
months = [{"league": {"id": "1", "name": "LILLE - OCTOBRE", "start": "2026-10-28", "status": done}, "model": oct_},
          {"league": {"id": "2", "name": "LILLE - NOVEMBRE", "start": "2026-11-25", "status": done}, "model": nov}]
page, text, notes = E.ranking_page(months, cfg, "2395742073934440447")
print(page); print(notes); print(text)

cfg_lille = dict(cfg, series={"LILLE": "Chti"})
assert page == "League_Local/2026/Rankings/Lille/Split_3"
assert "{{DISPLAYTITLE:Chti League - Split 3 - Off season}}" in text
assert "|name3=Split 3|link3=League_Local/2026/Rankings/Lille/Split_3" in text
assert "|name1=October|link1=League_Local/2026/Lille/October\n|name2=November|link2=League_Local/2026/Lille/November" in text
assert "|sdate=2026-10-01\n|edate=2026-11-30" in text
assert "|bracket=https://competitive.eva.gg/fr/circuit/2395738311350114303/competitions/region/2395742073934440447" in text
assert "* Seeding for Chti League 2027." in text
assert "|ranking-name=eva2026llLille" in text
assert "|tournament1=Chti League - October\n|tournament1name=[[League_Local/2026/Lille/October|October]]\n|tournament1finished=true" in text
assert "|current-stage=3" in text and "|started=true" in text and "|finished=true" in text
# points : Warthox 100+100, SecBlue 35(D3 1st)+85 ...
assert "|team1={{RankingsTableRow|Warthox Lille|bg=up}}" in text, text
assert "|{{Slot|place=1|qualified1=y|{{Opponent|Warthox Lille}}}}" in text
assert "|qualifies1=League_Local/2027/Lille/January|qualifies1name=January 2027 - Div1" in text
assert "|qualifies3=League_Local/2027/Lille/January|qualifies3name=January 2027 - Div3" in text
assert text.count("{{RankingsTableRow|") == 10 and text.count("|pbg") == 12
assert "|pbg4=up\n|pbg5=stay" in text and "|pbg9=down" in text
# joueurs réunis sur les 2 mois, sans tag
assert "|{{Person|Etienne|flag=fr}}" in text and "|{{Person|Kyrian|flag=fr}}" in text and "|{{Person|HL|flag=fr}}" in text
assert text.count("{{") == text.count("}}"), (text.count("{{"), text.count("}}"))
assert "|concept=Prizepoint_subobjects_ll_2026" in text

# split pas terminé : décembre pas encore joué -> pas de places ni de couleurs
months2 = months + [{"league": {"id": "3", "name": "LILLE - DECEMBRE", "start": "2026-12-16",
                                "status": E.STATUS_FR["pending"]}, "model": None}]
months2[1] = dict(months2[1], league=dict(months2[1]["league"], status=E.STATUS_FR["running"]))
p2, t2, n2 = E.ranking_page(months2, cfg)
assert "|edate=2026-12-31" in t2 and "|tournament3=Chti League - December" in t2
assert "|tournament2finished=false" in t2 and "|finished=true" not in t2 and "|started=true" in t2
assert "|bg=}}" in t2 and "|bg=up" not in t2 and "|{{Slot|{{Opponent|}}}}" in t2 and "#Standings" not in t2
assert "|bracket=\n" in t2
assert t2.count("{{") == t2.count("}}")
assert any("pas fini" in n for n in n2)

# 4 divisions : 3e division en staydown
assert [E.ranking_pbg(p, 4) for p in (1, 5, 9, 13, 16)] == ["up", "stay", "staydown", "down", "down"]
assert [E.ranking_pbg(p, 2) for p in (1, 5)] == ["up", "down"] and E.ranking_pbg(3, 1) == "stay"

# split_leagues : même saison et même année seulement, dans l'ordre des mois
city = {"name": "LILLE", "id": "9", "leagues": [
    {"id": "5", "name": "LILLE - DECEMBRE", "season": "S3", "start": "2026-12-01", "end": "2026-12-31"},
    {"id": "4", "name": "LILLE - OCTOBRE", "season": "S3", "start": "2026-10-01", "end": "2026-10-31"},
    {"id": "3", "name": "LILLE - OCTOBRE", "season": "S3", "start": "2025-10-01", "end": "2025-10-31"},
    {"id": "2", "name": "LILLE - SEPTEMBRE", "season": "S2", "start": "2026-09-01", "end": "2026-09-30"}]}
assert [lg["id"] for lg in E.split_leagues(city, city["leagues"][0])] == ["4", "5"]
print("OK ranking")
