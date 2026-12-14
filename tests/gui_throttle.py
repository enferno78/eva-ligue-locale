"""Le programme démarre et affiche le nombre de requêtes après un chargement (API simulée)."""
import json, sys, time, tempfile, os
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()  # réglages de test isolés
sys.path.insert(0, sys.argv[1])
import eva_ligue_locale as E
E.DEFAULT_CONFIG["assistant_fait"] = True
E.REQUEST_INTERVAL = 0.05

def fake(path, params=None, source=None):
    if path.startswith("/tournaments/"):
        return {"id": "9", "name": "Amiens - Octobre 2026", "size": 4, "status": "completed"}
    if path.startswith("/matches/"):
        return {"id": path.rsplit("/", 1)[1]}
    return {"items": [], "range": {"total": 0}}

E._api_get_once = fake
app = E.App()
app.update()
app.id_var.set("https://competitive.eva.gg/fr/tournaments/9/")
app.load()
end = time.time() + 20
while app.loading and time.time() < end:
    app.update(); time.sleep(0.05)
for _ in range(20):
    app.update(); time.sleep(0.02)
status = app.status_var.get()
print("status:", status)
assert "requêtes envoyées au site" in status, status
app.destroy()
print("OK gui throttle")
