"""Limitation des requêtes vers le site EVA : une à la fois, pause entre deux, arrêt si surcharge."""
import email.message
import json
import os, sys, tempfile
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()  # réglages de test isolés
import threading
import time
import urllib.error

sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else ".")
import eva_ligue_locale as E

E.REQUEST_INTERVAL = 0.2
BASE = E.source_of("competitive")["api"]
log = []          # (début, fin) de chaque requête
active = [0, 0]   # requêtes en cours, maximum observé
script = []       # réponses à renvoyer : dict, ("http", code, retry_after) ou ("timeout",) ; vide = {"ok": 1}
delay = [0.05]


class Resp:
    def __init__(self, url, data):
        self.url, self.body = url, json.dumps(data).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def geturl(self):
        return self.url

    def read(self, n):  # comme une vraie réponse : lue morceau par morceau
        chunk, self.body = self.body[:n], self.body[n:]
        return chunk


class FakeOpener:
    def open(self, req, timeout=None):
        active[0] += 1
        active[1] = max(active[1], active[0])
        start = time.monotonic()
        time.sleep(delay[0])
        active[0] -= 1
        log.append((start, time.monotonic()))
        item = script.pop(0) if script else {"ok": 1}
        if isinstance(item, tuple) and item[0] == "http":
            hdrs = email.message.Message()
            if item[2] is not None:
                hdrs["Retry-After"] = str(item[2])
            raise urllib.error.HTTPError(req.full_url, item[1], "err", hdrs, None)
        if isinstance(item, tuple) and item[0] == "timeout":
            raise TimeoutError("timed out")
        return Resp(req.full_url, item)


E._OPENER = FakeOpener()


def reset():
    log.clear(); script.clear(); active[:] = [0, 0]; delay[0] = 0.05
    E._REQ.update(next=0.0, errors=0, paused_until=0.0)


def gaps():
    return [b[0] - a[1] for a, b in zip(log, log[1:])]


def starts():
    return [b[0] - a[0] for a, b in zip(log, log[1:])]


# 1. plusieurs fils en même temps : une seule requête à la fois, au moins 0,2 s entre deux
reset()
threads = [threading.Thread(target=lambda: [E.api_get("/tournaments/1") for _ in range(3)]) for _ in range(3)]
[t.start() for t in threads]; [t.join() for t in threads]
assert len(log) == 9 and active[1] == 1, (len(log), active)
assert min(starts()) >= 0.19 and min(gaps()) >= 0, starts()  # 0,2 s entre deux départs, jamais deux en même temps
print("OK une à la fois, pause", round(min(starts()), 2))

# 2. site lent (0,4 s, au-delà du seuil de 0,3 s) : on attend aussi longtemps avant la suivante
E.SLOW_RESPONSE = 0.3
reset(); delay[0] = 0.4
E.api_get("/a"); E.api_get("/b")
assert gaps()[0] >= 0.39, gaps()
print("OK site lent", round(gaps()[0], 2))
# site normal (0,1 s) : pas d'attente en plus, juste 0,2 s entre deux départs
reset(); delay[0] = 0.1
E.api_get("/a"); E.api_get("/b")
assert 0.19 <= starts()[0] < 0.3, starts()
print("OK site normal", round(starts()[0], 2))

# 3. 429 avec Retry-After: 1 -> une seule nouvelle tentative, 1 s plus tard
reset(); before = E.api_request_count()
script[:] = [("http", 429, 1), {"ok": 2}]
assert E.api_get("/c") == {"ok": 2}
assert E.api_request_count() - before == 2 and gaps()[0] >= 0.99, gaps()
print("OK 429 attente", round(gaps()[0], 2))

# 4. 429 deux fois -> erreur claire, pas de 3e essai
reset(); script[:] = [("http", 429, 0), ("http", 429, 0)]
try:
    E.api_get("/d"); raise AssertionError("pas d'erreur")
except E.ApiError as e:
    assert e.status == 429 and "ralentir" in str(e), e
assert len(log) == 2
print("OK 429 x2 :", E.ApiError.__name__)

# 5. 404 / 403 : pas une surcharge, pas de pause
reset(); script[:] = [("http", 404, None)] * 5
for _ in range(5):
    try:
        E.api_get("/e")
    except E.ApiError as e:
        assert e.status == 404
assert E._REQ["paused_until"] == 0.0
print("OK 404 sans pause")

# 6. 3 erreurs serveur / délais dépassés d'affilée -> pause de 5 min, plus aucune requête envoyée
reset(); script[:] = [("http", 500, None), ("timeout",), ("http", 502, None)]
errs = []
for _ in range(3):
    try:
        E.api_get("/f")
    except E.ApiError as e:
        errs.append(e)
assert [e.status for e in errs] == [500, "timeout", "paused"], [e.status for e in errs]
assert "5 minutes" in str(errs[-1]), errs[-1]
n = len(log)
try:
    E.api_get("/g"); raise AssertionError("pas de pause")
except E.ApiError as e:
    assert e.status == "paused" and "réessaie dans 5 min" in str(e), e
assert len(log) == n
print("OK pause :", errs[-1])

# 7. une réussite remet le compteur d'erreurs à zéro
reset(); script[:] = [("http", 500, None), ("http", 500, None), {"ok": 1}, ("http", 500, None), ("http", 500, None)]
for _ in range(5):
    try:
        E.api_get("/h")
    except E.ApiError:
        pass
assert E._REQ["paused_until"] == 0.0
print("OK remise à zéro")

# 8. détail des maps : en série, et une pause de sécurité arrête le chargement
reset()
matches = {"items": [{"id": str(i), "status": "completed"} for i in range(1, 5)], "range": {"total": 4}}
script[:] = [{"id": "9", "name": "T"}, {"items": [], "range": {"total": 0}}, {"items": [], "range": {"total": 0}},
             {"items": [], "range": {"total": 0}}, matches, {"id": "1"}, {"id": "2"}, {"id": "3"}, {"id": "4"}]
raw = E.fetch_raw("9", with_maps=True)
assert sorted(raw["match_details"]) == ["1", "2", "3", "4"], raw["match_details"]
assert active[1] == 1 and len(log) == 9, (active, len(log))
reset()
script[:] = [{"id": "9", "name": "T"}, {"items": [], "range": {"total": 0}}, {"items": [], "range": {"total": 0}},
             {"items": [], "range": {"total": 0}}, matches,
             ("http", 500, None), ("http", 500, None), ("http", 500, None), {"id": "4"}]
try:
    E.fetch_raw("9", with_maps=True); raise AssertionError("pas d'arrêt")
except E.ApiError as e:
    assert e.status == "paused"
assert len(log) == 8, len(log)
print("OK fetch_raw en série + arrêt si surcharge")
print("ALL OK")
