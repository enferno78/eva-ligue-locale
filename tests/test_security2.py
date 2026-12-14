"""Sécurité des nouvelles fonctions : messages Discord, écritures de fichiers, cache, favori."""
import json, os, sys, tempfile, threading
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()  # réglages de test isolés
sys.path.insert(0, sys.argv[1])
import eva_ligue_locale as E

# 1. un nom d'équipe ne peut pas pinger tout le serveur ni cacher un lien
for bad in ("@everyone", "@here", "<@123456789>", "<@&987>", "<#42>", "[clique](https://phishing.example)"):
    out = E.discord_safe(bad)
    assert "@everyone" not in out and "@here" not in out and "<@" not in out and "<#" not in out and "](" not in out, out
msg = E.referent_message("LILLE", "novembre 2026", ["équipe sans joueurs inscrits : @everyone"],
                         "https://competitive.eva.gg/fr/tournaments/1/", "@RefLille")
assert "@everyone" not in msg and msg.startswith("Salut @RefLille,"), msg   # le pseudo du référent reste une vraie mention
assert E.discord_safe("Up (Amiens)") == "Up (Amiens)"
print("OK discord")

# 2. écritures en même temps : fichier toujours valide, aucun fichier temporaire oublié
d = tempfile.mkdtemp()
path = os.path.join(d, "x.json")
errors = []
def writer(n):
    try:
        for i in range(40):
            E.write_json_atomic(path, {"writer": n, "i": i, "pad": "x" * 2000})
    except Exception as e:
        errors.append(e)
ts = [threading.Thread(target=writer, args=(n,)) for n in range(6)]
[t.start() for t in ts]; [t.join() for t in ts]
assert not errors, errors
assert json.load(open(path))["i"] == 39 and os.listdir(d) == ["x.json"], os.listdir(d)
print("OK écriture atomique")

# 3. deux enregistrements de réglages en même temps : rien n'est perdu
os.makedirs(E.DATA_DIR, exist_ok=True)
json.dump({"referents": {"A": "@a"}}, open(E.CONFIG_PATH, "w", encoding="utf-8"))
def save_general(i):
    E.save_team_mappings({f"Team{i}": f"Team {i}"})
def save_city(i):
    E.save_city_team_mappings({"LILLE": {f"Up{i}": f"Up{i} (Lille)"}})
ts = [threading.Thread(target=f, args=(i,)) for i in range(15) for f in (save_general, save_city)]
[t.start() for t in ts]; [t.join() for t in ts]
cfg = json.load(open(E.CONFIG_PATH, encoding="utf-8"))
assert len(cfg["equipes"]) == 15 and len(cfg["equipes_par_ville"]["LILLE"]) == 15 and cfg["referents"] == {"A": "@a"}
print("OK réglages")

# 4. cache des équipes : une vérification ne fait pas oublier celles d'avant
def fake_lp(params, kind, cfg=None, post=False, progress=None):
    text = params["text"]
    import re
    parts = []
    for i, name in re.findall(r"LPTEAMSTART(\d+)X \{\{TeamShort\|(.*?)\}\}", text):
        parts.append(f'LPTEAMSTART{i}X <span data-highlighting-class="{name}">x</span> LPTEAMEND{i}X')
    return {"parse": {"text": " ".join(parts)}}
E.lp_request = fake_lp
E.check_teams_on_liquipedia(["Alpha"])
E.check_teams_on_liquipedia(["Bravo"], use_cache=False)
cache = json.load(open(E.TEAM_CACHE_PATH, encoding="utf-8"))
assert set(cache) == {"alpha", "bravo"}, cache
print("OK cache")

# 5. favori : n'utilise plus le presse-papiers, valeurs limitées, ne clique jamais sur « Create »
bm = E.TEAM_TEMPLATE_BOOKMARKLET
assert "clipboard" not in bm and "{1,3000}" in bm and ".slice(0,200)" in bm
assert ".submit(" not in bm and ".click(" not in bm and "wpCreateOverwrite" not in bm
print("ALL OK security2")
