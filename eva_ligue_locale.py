# -*- coding: utf-8 -*-
"""
EVA – Ligue locale
------------------
Entre l'ID (ou le lien) d'une page de tournoi competitive.eva.gg et le
programme affiche toutes les infos : tournoi, équipes et joueurs,
classements par division, matchs par round avec le détail des maps.
L'onglet « Liquipedia » génère la page complète (infobox, format, prize pool,
participants, matchs) prête à coller. Les correspondances de noms (séries,
équipes, maps…) se règlent dans liquipedia_config.json, rangé dans
%APPDATA%\\EVA Ligue Locale (il survit aux mises à jour du programme).

Aucune dépendance externe : Python 3.12 recommandé (3.8+ fonctionne), avec Tkinter (inclus sous Windows).
Installer : double-clic sur « Installer EVA Ligue Locale.pyw » (voir LISEZMOI.txt).
"""

import os
import sys

# Lancé par double-clic depuis un dossier (Téléchargements…), Python cherche d'abord les modules dans le
# dossier du programme : un fichier json.py, ssl.py ou tkinter.py qui y traînerait serait exécuté à la
# place du vrai module. Le programme tient en un seul fichier : on enlève ce dossier avant tout import.
if (__name__ == "__main__" and not getattr(sys, "frozen", False) and sys.path and sys.path[0]
        and os.path.normcase(os.path.abspath(sys.path[0])) == os.path.normcase(os.path.dirname(os.path.abspath(__file__)))):
    del sys.path[0]

import base64
import calendar
import copy
import csv
import difflib
import hashlib
import html
import io
import json
import math
import queue
import re
import shutil
import ssl
import string
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zlib
from datetime import datetime

import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import tkinter.font as tkfont

# Deux sites, même API (competitive.eva.gg est un site Toornament) :
#  - competitive.eva.gg : ligues et tournois officiels EVA
#  - play.toornament.com : tous les tournois EVA (After-H Battle Arena), y compris ceux des salles
SOURCES = {
    "competitive": {"api": "https://competitive.eva.gg/api",
                    "page": "https://competitive.eva.gg/fr/tournaments/{id}/",
                    "label": "competitive.eva.gg"},
    "toornament": {"api": "https://play.toornament.com/api",
                   "page": "https://play.toornament.com/fr/tournaments/{id}/",
                   "label": "play.toornament.com"},
}
DEFAULT_SOURCE = "competitive"
API_BASE = SOURCES[DEFAULT_SOURCE]["api"]
PAGE_URL = SOURCES[DEFAULT_SOURCE]["page"]


def source_of(source):
    return SOURCES.get(source) or SOURCES[DEFAULT_SOURCE]
USER_AGENT = "EVA-Ligue-Locale/2.7 (+https://github.com/enferno78/eva-ligue-locale)"
PAGE_SIZE = 50
TIMEOUT = 20

STATUS_FR = {
    "pending": "À venir",
    "setup": "En préparation",
    "running": "En cours",
    "completed": "Terminé",
    "archived": "Archivé",
}
REGISTRATION_FR = {
    "open": "Ouvertes",
    "opened": "Ouvertes",
    "closed": "Fermées",
    "finished": "Terminées",
    "pending": "Pas encore ouvertes",
    "upcoming": "Pas encore ouvertes",
}
STAGE_TYPE_FR = {
    "pools": "Divisions (round robin)",
    "league": "Ligue",
    "swiss": "Système suisse",
    "single_elimination": "Élimination simple",
    "double_elimination": "Élimination double",
    "bracket_groups": "Divisions à élimination",
    "ffa_league": "Ligue FFA",
    "ffa_bracket": "Bracket FFA",
}
CUSTOM_FIELD_LABELS = {
    "capitaine_de_l_equipe_": "Capitaine",
    "compte_x_de_l_equipe_": "Compte X",
    "instagram_du_joueur_": "Instagram",
}


# ---------------------------------------------------------------------------
# Accès à l'API competitive.eva.gg
# ---------------------------------------------------------------------------

class ApiError(Exception):
    def __init__(self, message, status=None, retry_after=None):
        super().__init__(message)
        self.status = status            # code HTTP, "timeout" ou "paused"
        self.retry_after = retry_after  # secondes demandées par le site (429/503)


MAX_RESPONSE_BYTES = 10 * 1024 * 1024  # une réponse de l'API ne dépasse jamais ça
MAX_PAGES = 200                        # garde-fou sur la pagination
MAX_STAGES = 20                        # une LL a 1 phase ; garde-fou
MAX_MATCH_DETAILS = 150                # une LL a ~20 matchs ; garde-fou sur le nombre de requêtes
REQUEST_DEADLINE = 60                  # s : durée max d'une réponse complète (sinon abandon)
MAX_API_TEXT = 500                     # longueur max d'un texte de l'API (nom d'équipe, de joueur, de ligue…)
MAX_API_LONG_TEXT = 20000              # description et règlement du tournoi
LONG_TEXT_KEYS = {"description", "rules", "presentation", "prize"}
# caractères invisibles qui inversent ou cachent l'ordre d'affichage (« Trojan Source ») : jamais utiles dans un nom
BIDI_RE = re.compile("[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]")

# Ménager le site EVA (demande du staff EVA France) : une seule requête à la fois,
# une pause entre deux requêtes, et un arrêt si le site montre des signes de surcharge.
REQUEST_INTERVAL = 0.5     # au moins 0,5 s entre deux requêtes : 2 requêtes par seconde au maximum
SLOW_RESPONSE = 2.0        # une réponse plus lente que ça = site chargé...
SLOW_RESPONSE_CAP = 10     # ...on attend alors aussi longtemps (10 s max) avant la requête suivante
MAX_RETRY_AFTER = 60       # attente maximale quand le site demande de ralentir (429/503)
MAX_SERVER_ERRORS = 3      # après 3 erreurs serveur ou délais dépassés d'affilée...
SERVER_PAUSE = 5 * 60      # ...le programme ne contacte plus le site pendant 5 minutes
_REQ_LOCK = threading.Lock()
_REQ = {"next": 0.0, "count": 0, "errors": 0, "paused_until": 0.0}
ID_RE = re.compile(r"\d{1,25}")


def safe_id(value):
    """Un ID du site ne contient que des chiffres : tout le reste est refusé
    (évite qu'une valeur piégée modifie l'adresse appelée)."""
    s = str(value if value is not None else "").strip()
    if not ID_RE.fullmatch(s):
        raise ApiError(f"Identifiant invalide : {s[:30]!r}")
    return s


def make_ssl_context():
    """HTTPS strict : certificat vérifié, nom du site vérifié, TLS 1.2 minimum."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    try:
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    except (AttributeError, ValueError):
        pass
    return ctx


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Aucune redirection suivie : la requête ne part jamais vers un autre site."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ApiError("Redirection refusée : competitive.eva.gg a renvoyé vers une autre adresse.")


_OPENER = urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPSHandler(context=make_ssl_context()))


def _reject_constant(name):
    raise ValueError(f"valeur JSON non valide : {name}")


def read_limited(resp, limit, deadline=None):
    """Lit au plus limit+1 octets, morceau par morceau, et abandonne si la réponse dépasse REQUEST_DEADLINE
    (le délai de TIMEOUT ne vaut que pour chaque morceau : un serveur qui envoie 1 octet toutes les 19 s
    pourrait sinon bloquer la requête pendant des heures)."""
    deadline = deadline or (time.monotonic() + REQUEST_DEADLINE)
    chunks, size = [], 0
    while size <= limit:
        if time.monotonic() > deadline:
            raise TimeoutError("réponse trop lente")
        chunk = resp.read(min(65536, limit + 1 - size))
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    return b"".join(chunks)


def trim_api(obj, key=None, depth=0):
    """Réponse de l'API nettoyée : textes raccourcis (un nom de 1 Mo ne peut plus bloquer le programme),
    caractères invisibles d'inversion de texte retirés, imbrication limitée."""
    if depth > 40:
        return None
    if isinstance(obj, str):
        return BIDI_RE.sub("", obj[:MAX_API_LONG_TEXT if key in LONG_TEXT_KEYS else MAX_API_TEXT])
    if isinstance(obj, dict):
        return {k: trim_api(v, k, depth + 1) for k, v in obj.items() if isinstance(k, str)}
    if isinstance(obj, list):
        return [trim_api(v, key, depth + 1) for v in obj]
    return obj


def json_strict(text):
    """json.loads sans NaN ni Infinity (une valeur infinie ferait planter les calculs et les pages)."""
    return json.loads(text, parse_constant=_reject_constant)


def to_int(text, lo, hi):
    """Nombre entier tapé par l'utilisateur (« 2 », « 2,5 »…), ramené entre lo et hi ; ValueError sinon."""
    try:
        n = int(float(str(text).strip().replace(",", ".")))
    except OverflowError:  # « inf », « 1e999 »
        raise ValueError(str(text))
    return max(lo, min(hi, n))


def _next_request_time(start, elapsed):
    """Heure de la prochaine requête : 0,5 s après le début de celle-ci (2 par seconde au plus),
    ou plus tard si le site a répondu lentement."""
    if elapsed >= SLOW_RESPONSE:
        return time.monotonic() + min(elapsed, SLOW_RESPONSE_CAP)
    return start + REQUEST_INTERVAL


def api_request_count():
    """Nombre de requêtes envoyées au site depuis le lancement du programme."""
    return _REQ["count"]


def _retry_after(headers):
    """En-tête Retry-After en secondes (plafonné), ou None."""
    value = (headers.get("Retry-After") if headers else None) or ""
    return min(int(value), MAX_RETRY_AFTER) if value.strip().isdigit() else None


def _is_overload(e):
    """Erreur qui montre que le site est surchargé ou en panne (et pas une erreur de notre côté)."""
    return e.status == "timeout" or (isinstance(e.status, int) and (e.status == 429 or e.status >= 500))


def api_get(path, params=None, source=DEFAULT_SOURCE):
    """Une requête à l'API en ménageant le site : une seule à la fois (même entre plusieurs
    chargements), au moins REQUEST_INTERVAL entre deux, plus longtemps si le site est lent,
    un seul nouvel essai quand il demande de ralentir, et une pause de sécurité s'il a l'air surchargé."""
    with _REQ_LOCK:
        now = time.monotonic()
        if now < _REQ["paused_until"]:
            minutes = int((_REQ["paused_until"] - now) // 60) + 1
            raise ApiError(f"Le site semble surchargé : pause de sécurité, réessaie dans {minutes} min.",
                           status="paused")
        for attempt in (1, 2):
            wait = _REQ["next"] - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            start = time.monotonic()
            _REQ["count"] += 1
            try:
                data = _api_get_once(path, params, source)
            except ApiError as e:
                _REQ["next"] = _next_request_time(start, time.monotonic() - start)
                if e.status in (429, 503) and attempt == 1:  # le site demande de ralentir : on attend puis 1 essai
                    _REQ["next"] = time.monotonic() + (e.retry_after or 10)
                    continue
                if _is_overload(e):
                    _REQ["errors"] += 1
                    if _REQ["errors"] >= MAX_SERVER_ERRORS:
                        _REQ["errors"] = 0
                        _REQ["paused_until"] = time.monotonic() + SERVER_PAUSE
                        raise ApiError(f"{e}. Le site semble surchargé : le programme arrête de le contacter "
                                       f"pendant {SERVER_PAUSE // 60} minutes.", status="paused")
                raise
            _REQ["next"] = _next_request_time(start, time.monotonic() - start)
            _REQ["errors"] = 0
            return data


def _api_get_once(path, params=None, source=DEFAULT_SOURCE):
    base = source_of(source)["api"]
    url = base + path
    if params:
        url += "?" + urllib.parse.urlencode(params, safe=",")
    req = urllib.request.Request(
        url, headers={"Accept": "application/json", "User-Agent": USER_AGENT}
    )
    try:
        with _OPENER.open(req, timeout=TIMEOUT) as resp:
            # on doit toujours être sur l'API en HTTPS
            if not resp.geturl().startswith(base + "/"):
                raise ApiError("Redirection inattendue hors du site du tournoi : requête annulée.")
            body = read_limited(resp, MAX_RESPONSE_BYTES)
            if len(body) > MAX_RESPONSE_BYTES:
                raise ApiError(f"Réponse trop grosse de l'API sur {path} : requête annulée.")
            data = trim_api(json_strict(body.decode("utf-8")))
            if not isinstance(data, dict):
                raise ApiError(f"Réponse inattendue de l'API sur {path}")
            return data
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise ApiError("Tournoi introuvable (404). Vérifie l'ID.", status=404)
        if e.code == 403:
            raise ApiError("Accès refusé par competitive.eva.gg (403).", status=403)
        if e.code in (429, 503):
            raise ApiError(f"Le site demande de ralentir (HTTP {e.code})", status=e.code,
                           retry_after=_retry_after(e.headers))
        raise ApiError(f"Erreur HTTP {e.code} sur {path}", status=e.code)
    except urllib.error.URLError as e:
        if isinstance(e.reason, ssl.SSLError):
            raise ApiError("Certificat HTTPS de competitive.eva.gg invalide : connexion refusée par sécurité.")
        if isinstance(e.reason, TimeoutError):
            raise ApiError(f"Le site ne répond pas ({e.reason})", status="timeout")
        raise ApiError(f"Connexion impossible à competitive.eva.gg ({e.reason})")
    except ssl.SSLError:
        raise ApiError("Certificat HTTPS de competitive.eva.gg invalide : connexion refusée par sécurité.")
    except TimeoutError as e:
        raise ApiError(f"Le site ne répond pas ({e})", status="timeout")
    except OSError as e:
        raise ApiError(f"Le site ne répond pas ({e})")
    except (ValueError, RecursionError):  # JSON illisible ou imbriqué à l'infini
        raise ApiError(f"Réponse illisible de l'API sur {path}")


def api_get_all(path, params, source=DEFAULT_SOURCE):
    """Récupère toutes les pages d'une liste paginée (offset/limit)."""
    items, offset = [], 0
    for _ in range(MAX_PAGES):
        data = api_get(path, dict(params, offset=offset, limit=PAGE_SIZE), source)
        batch = data.get("items") or []
        if not isinstance(batch, list):
            raise ApiError(f"Réponse inattendue de l'API sur {path}")
        items.extend(b for b in batch if isinstance(b, dict))
        rng = data.get("range") if isinstance(data.get("range"), dict) else {}
        total = rng.get("total", len(items))
        offset += len(batch)
        if not batch or not isinstance(total, int) or offset >= total:
            return items
    return items


def extract_tournament_id(text):
    """Accepte un ID seul ou un lien competitive.eva.gg/.../tournaments/<id>/..."""
    text = (text or "").strip()
    m = re.search(r"tournaments/(\d{1,25})(?!\d)", text)
    if m:
        return m.group(1)
    if re.fullmatch(r"\d{5,25}", text):
        return text
    nums = re.findall(r"(?<!\d)\d{15,25}(?!\d)", text)
    return nums[-1] if nums else None


def extract_target(text):
    """('tournament', id) pour un lien de tournoi, ('region', id) pour un lien de salle
    (…/competitions/region/<id>), ('auto', id) pour un ID seul."""
    text = (text or "").strip()
    m = re.search(r"tournaments/(\d+)", text)
    if m:
        return "tournament", m.group(1)
    m = re.search(r"region/(\d+)", text)
    if m:
        return "region", m.group(1)
    tid = extract_tournament_id(text)
    return ("auto", tid) if tid else None


def detect_source(text):
    """Site du lien collé : 'toornament' (play.toornament.com), 'competitive' (competitive.eva.gg)
    ou None (ID seul : on essaie les deux). Seuls ces deux sites sont appelés, quel que soit le lien."""
    host = ""
    m = re.match(r"\s*(?:https?://)?([^/\s?#]+)", text or "")
    if m:
        host = m.group(1).lower()
    if host == "toornament.com" or host.endswith(".toornament.com"):
        return "toornament"
    if host == "eva.gg" or host.endswith(".eva.gg"):
        return "competitive"
    return None


LL_CIRCUIT_ID = "2395738311350114303"  # circuit « LOCAL LEAGUES » de competitive.eva.gg


def _digits(value):
    s = clean(value)
    return s if ID_RE.fullmatch(s) else ""  # ID non numérique -> ignoré


def league_entry(t, source=DEFAULT_SOURCE):
    region = t.get("circuitRegion") if isinstance(t.get("circuitRegion"), dict) else {}
    return {
        "source": source if source in SOURCES else DEFAULT_SOURCE,
        "id": _digits(t.get("id")),
        "name": clean(t.get("fullName") or t.get("name")),
        "region": clean(region.get("name")),
        "region_id": _digits(region.get("id")),
        "start": str(t.get("scheduledDateStart") or "")[:10],
        "end": str(t.get("scheduledDateEnd") or "")[:10],
        "status": STATUS_FR.get(t.get("status"), clean(t.get("status"))),
        "season": clean((t.get("circuitSeason") or {}).get("name")) if isinstance(t.get("circuitSeason"), dict) else "",
    }


def league_sort_key(lg):
    """Ordre chronologique d'une ligue : année puis mois du nom (« … - NOVEMBRE »).
    Les dates du site ne suffisent pas (certaines salles mettent la même date de début partout)."""
    date = lg.get("end") or lg.get("start") or ""
    year = int(date[:4]) if re.match(r"\d{4}", date) else 0
    month = month_from_name(lg.get("name"))
    if not month and re.match(r"\d{4}-\d{2}", lg.get("start") or ""):
        month = int(lg["start"][5:7])
    return (year, month or 0, lg.get("end") or "", int(lg["id"]) if str(lg.get("id")).isdigit() else 0)


def fetch_region_leagues(region_id, source=DEFAULT_SOURCE):
    """Toutes les ligues (une par mois) d'une salle, la plus récente en premier."""
    items = api_get_all("/tournaments", {"circuit_region_ids": safe_id(region_id)}, source)
    leagues = [lg for lg in (league_entry(t, source) for t in items) if lg["id"]]
    leagues.sort(key=league_sort_key, reverse=True)
    return leagues


def fetch_ll_cities():
    """Toutes les villes (salles) qui ont des ligues locales, triées par nom."""
    items = api_get_all("/tournaments", {"circuit_ids": LL_CIRCUIT_ID})
    cities = {}
    for t in items:
        lg = league_entry(t)
        if not lg["id"] or not lg["region_id"]:
            continue
        city = cities.setdefault(lg["region_id"], {"id": lg["region_id"], "name": lg["region"], "leagues": []})
        city["leagues"].append(lg)
    for city in cities.values():
        city["leagues"].sort(key=league_sort_key, reverse=True)
    return sorted(cities.values(), key=lambda c: c["name"].lower())


# ---------------------------------------------------------------------------
# Suivi des villes : dernier mois déjà vu, pour repérer un nouveau mois
# ---------------------------------------------------------------------------

MAX_LOCAL_FILE_BYTES = 2 * 1024 * 1024  # réglages / suivi : petits fichiers


def read_json_file(path):
    """Lit un petit fichier JSON local (taille limitée)."""
    with open(path, encoding="utf-8-sig") as f:
        text = f.read(MAX_LOCAL_FILE_BYTES + 1)
    if len(text) > MAX_LOCAL_FILE_BYTES:
        raise ValueError("fichier trop gros")
    return json_strict(text)


_config_lock = threading.RLock()  # réglages / cache : une seule lecture-modification-écriture à la fois


def write_json_atomic(path, data):
    """Écrit d'abord un fichier temporaire (nom unique, dans le même dossier) puis le remplace :
    jamais de fichier à moitié écrit, même si deux écritures arrivent en même temps."""
    folder = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def load_follow_state(path=None):
    """Fichier de suivi, nettoyé : seules des valeurs du bon type sont gardées."""
    try:
        data = read_json_file(path or STATE_PATH)
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(data, dict):
        return {}
    villes = {}
    if isinstance(data.get("villes"), dict):
        for city_id, seen in data["villes"].items():
            if isinstance(city_id, str) and ID_RE.fullmatch(city_id) and isinstance(seen, dict):
                villes[city_id] = {"last_id": _digits(seen.get("last_id")),
                                   "last_name": clean(seen.get("last_name"))[:200]}
    state = {"villes": villes, "auto": auto_state(data), "mois": clean_month_summaries(data)}
    if isinstance(data.get("derniere_ville"), str):
        state["derniere_ville"] = data["derniere_ville"][:100]
    return state


def save_follow_state(state, path=None):
    try:
        write_json_atomic(path or STATE_PATH, state)
    except OSError:
        pass


RECHECK_MS = 30 * 60 * 1000  # nouvelle vérification des villes toutes les 30 minutes


def find_new_months(cities, state):
    """Villes dont le mois le plus récent n'a pas encore été vu.

    Une ville jamais vue est enregistrée sans alerte (point de départ).
    Retourne (liste de {city, league, previous}, état modifié ?)."""
    villes = state.setdefault("villes", {})
    new, changed = [], False
    for city in cities:
        if not city.get("leagues"):
            continue
        newest = city["leagues"][0]
        seen = villes.get(city["id"])
        if not seen:
            villes[city["id"]] = {"last_id": newest["id"], "last_name": newest["name"]}
            changed = True
        elif seen.get("last_id") != newest["id"]:
            new.append({"city": city, "league": newest, "previous": seen.get("last_name")})
    return new, changed


def check_new_month(city_id, leagues, state):
    """Compare la ligue la plus récente d'une ville avec la dernière vue.
    Retourne (ligue la plus récente, nouvelle ?, nom de l'ancienne)."""
    newest = leagues[0]
    seen = (state.get("villes") or {}).get(city_id) or {}
    is_new = seen.get("last_id") != newest["id"]
    state.setdefault("villes", {})[city_id] = {"last_id": newest["id"], "last_name": newest["name"]}
    return newest, is_new, seen.get("last_name")


def fetch_match_details(matches, source=DEFAULT_SOURCE, progress=None):
    """Détail (maps et scores) des matchs joués, une requête après l'autre pour ménager le site."""
    ids = [_digits(m.get("id")) for m in matches if m.get("status") in ("completed", "running")]
    ids = [i for i in ids if i][:MAX_MATCH_DETAILS]  # IDs numériques seulement, nombre plafonné
    details = {}
    for done, mid in enumerate(ids, 1):
        if progress:
            progress(f"Détail des maps ({done}/{len(ids)})…")
        try:
            details[mid] = api_get(f"/matches/{mid}", None, source)
        except ApiError as e:
            if e.status == "paused":  # site surchargé : on arrête tout de suite
                raise
    return details


def fetch_raw(tid, with_maps=True, progress=None, source=DEFAULT_SOURCE, with_region=True, known_leagues=None):
    """Télécharge toutes les données brutes d'un tournoi.
    with_region=False : ne charge pas la liste des mois de la salle (inutile pour un lot).
    known_leagues : {ID de salle: ligues} déjà connues (liste des villes) : pas besoin de les redemander."""
    def step(msg):
        if progress:
            progress(msg)

    tid = safe_id(tid)
    step("Infos du tournoi…")
    tournament = api_get(f"/tournaments/{tid}", source=source)
    step("Équipes…")
    participants = api_get_all("/participants", {"tournament_ids": tid}, source)
    step("Phases et divisions…")
    stages = api_get_all("/stages", {"tournament_ids": tid}, source)
    groups = api_get_all("/groups", {"tournament_ids": tid}, source)
    step("Classements…")
    ranking = []
    for st in stages[:MAX_STAGES]:
        try:
            ranking += api_get_all("/ranking-items", {"stage_ids": safe_id(st.get("id"))}, source)
        except ApiError:
            pass  # phase sans classement (bracket…) ou ID invalide
    step("Matchs…")
    matches = api_get_all("/matches", {"tournament_ids": tid}, source)

    details = fetch_match_details(matches, source, step) if with_maps else {}

    # les autres ligues de la même salle (pour savoir quels mois existent)
    region_leagues = []
    region_id = _digits(_id(tournament.get("circuitRegion")) if isinstance(tournament.get("circuitRegion"), dict) else None)
    if region_id and with_region:
        if known_leagues and region_id in known_leagues:
            region_leagues = list(known_leagues[region_id])  # déjà dans la liste des villes : 0 requête
        else:
            step("Mois disponibles de la salle…")
            try:
                region_leagues = fetch_region_leagues(region_id, source)
            except ApiError:
                pass

    return {
        "tournament": tournament,
        "participants": participants,
        "stages": stages,
        "groups": groups,
        "ranking": ranking,
        "matches": matches,
        "match_details": details,
        "source": source if source in SOURCES else DEFAULT_SOURCE,
        "region_leagues": region_leagues,
    }


# ---------------------------------------------------------------------------
# Mise en forme des données
# ---------------------------------------------------------------------------

def clean(s):
    return re.sub(r"\s+", " ", BIDI_RE.sub("", str(s))).strip() if s is not None else ""


def _id(obj):
    return (obj or {}).get("id")


def division_name(name):
    """Nom d'une division : « Groupe / Group / Poule » devient « Division »."""
    s = clean(name)
    s = re.sub(r"\b(?:Groupes|Groups|Poules)\b", "Divisions", s, flags=re.I)
    s = re.sub(r"\b(?:Groupe|Group|Poule)\b", "Division", s, flags=re.I)
    if re.fullmatch(r"[A-Za-z0-9]{1,2}", s):  # groupe nommé juste « 1 » ou « A »
        s = f"Division {s}"
    return s or "Division"


def pretty_key(key):
    if not key:
        return ""
    if key in CUSTOM_FIELD_LABELS:
        return CUSTOM_FIELD_LABELS[key]
    return clean(key.replace("_", " ")).capitalize()


def fmt_date(s):
    if not s:
        return "—"
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").strftime("%d/%m/%Y")
    except ValueError:
        return s


TZ_NAME_RE = re.compile(r"[A-Za-z]{1,20}(?:/[A-Za-z0-9_+\-]{1,30}){0,2}")


def get_zone(tzname):
    """Fuseau horaire nommé par le site (ex. Europe/Paris), ou None.
    Le nom est vérifié avant usage : pas de chemin de fichier (../) déguisé en fuseau."""
    if not isinstance(tzname, str) or not TZ_NAME_RE.fullmatch(tzname) or ".." in tzname:
        return None
    try:
        from zoneinfo import ZoneInfo  # Python 3.9+
        return ZoneInfo(tzname)
    except Exception:
        return None  # pas de base de fuseaux (Windows sans tzdata) -> heure du PC


def to_local(iso, tzname=None):
    if not iso or not isinstance(iso, str) or len(iso) > 40:
        return None
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        tz = get_zone(tzname)
        return dt.astimezone(tz) if tz else dt.astimezone()
    except (ValueError, OverflowError, OSError):
        return None


def fmt_dt(iso, tzname=None):
    dt = to_local(iso, tzname)
    return dt.strftime("%d/%m/%Y %H:%M") if dt else "—"


def fmt_day(iso, tzname=None):
    """Date locale au format AAAA-MM-JJ (celui de Liquipedia)."""
    dt = to_local(iso, tzname)
    return dt.strftime("%Y-%m-%d") if dt else ""


TZ_BY_OFFSET = {0: "UTC", 1: "CET", 2: "CEST", 3: "AST", 4: "GST"}


def tz_abbr(dt):
    """Abréviation du fuseau (CET, CEST…) pour {{Abbr/…}}."""
    name = dt.tzname() or ""
    if re.fullmatch(r"[A-Z]{2,5}", name):
        return name
    hours = dt.utcoffset().total_seconds() / 3600
    return TZ_BY_OFFSET.get(hours, f"UTC{hours:+g}")


def fixed_lp_datetime(day_iso, hhmm, tzname=None):
    """Date Liquipedia à heure fixe, ex. ('2026-10-27', '19:40') -> '2026-10-27 - 19:40 {{Abbr/CET}}'."""
    try:
        naive = datetime.strptime(f"{day_iso} {hhmm}", "%Y-%m-%d %H:%M")
    except ValueError:
        return ""
    tz = get_zone(tzname)
    try:
        dt = naive.replace(tzinfo=tz) if tz else naive.astimezone()  # sinon : fuseau du PC
    except (OverflowError, OSError):
        return ""
    return f"{day_iso} - {hhmm} {{{{Abbr/{tz_abbr(dt)}}}}}"


def fmt_lp_datetime(iso, tzname=None):
    """Date Liquipedia : '2026-10-25 - 11:30 {{Abbr/CET}}'."""
    dt = to_local(iso, tzname)
    if not dt:
        return ""
    return f"{dt:%Y-%m-%d} - {dt:%H:%M} {{{{Abbr/{tz_abbr(dt)}}}}}"


def _iso_date(v):
    """Date AAAA-MM-JJ venant de l'API, ou "" si le format est inattendu."""
    s = str(v or "")[:10]
    return s if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s) else ""


def _num(v):
    """Nombre venant de l'API, ou None si ce n'en est pas un (une valeur piégée ne passe pas)."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v if math.isfinite(v) and abs(v) <= 1e12 else None
    if isinstance(v, str) and re.fullmatch(r"-?\d{1,9}(\.\d{1,6})?", v.strip()):
        return float(v) if "." in v else int(v)
    return None


def losses_with_forfeits(props):
    """Défaites en comptant les forfaits comme des défaites."""
    losses = _num(props.get("losses")) or 0
    played, wins, draws = _num(props.get("played")), _num(props.get("wins")), _num(props.get("draws")) or 0
    forfeits = _num(props.get("forfeits")) or 0
    if played is not None and wins is not None:
        return max(losses, played - wins - draws)
    if _num(props.get("losses")) is None and not forfeits:
        return None
    return losses + forfeits


def fmt_num(v):
    if v is None:
        return "-"
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v)


def fmt_diff(v):
    if v is None:
        return "-"
    return f"+{fmt_num(v)}" if v > 0 else fmt_num(v)


def ordinal_fr(n):
    if n is None:
        return "-"
    return "1er" if n == 1 else f"{n}e"


MONTH_NAMES_EN = ["January", "February", "March", "April", "May", "June", "July",
                  "August", "September", "October", "November", "December"]


def available_months(region_leagues, tournament):
    """Mois (en anglais, dans l'ordre) des ligues de la salle sur competitive.eva.gg.
    Sans liste de la salle : les 12 mois."""
    if not region_leagues:
        return list(MONTH_NAMES_EN)
    nums = set()
    for lg in list(region_leagues) + [{"name": tournament.get("fullName") or tournament.get("name"),
                                       "start": (tournament.get("scheduledDateStart") or "")[:10]}]:
        n = month_from_name(lg.get("name"))
        if not n and re.match(r"\d{4}-\d{2}", lg.get("start") or ""):
            n = int(lg["start"][5:7])
        if n:
            nums.add(n)
    return [MONTH_NAMES_EN[n - 1] for n in sorted(nums)] or list(MONTH_NAMES_EN)


def build_model(raw):
    """Transforme les réponses de l'API en structure simple à afficher."""
    t = raw.get("tournament") or {}
    tz = t.get("timezone")
    participants = raw.get("participants") or []
    matches_raw = raw.get("matches") or []

    map_labels = {}
    disc = ((t.get("settings") or {}).get("discipline") or {}).get("map") or {}
    for key, val in disc.items():
        map_labels[key] = (val or {}).get("label") or pretty_key(key)

    stages = sorted(raw.get("stages") or [], key=lambda s: s.get("number") or 0)
    stage_by_id = {s.get("id"): s for s in stages}
    multi_stage = len(stages) > 1

    def stage_of(g):
        return stage_by_id.get(_id(g.get("stage"))) or {}

    groups = sorted(
        raw.get("groups") or [],
        key=lambda g: (stage_of(g).get("number") or 0, g.get("number") or 0),
    )

    divisions, div_by_group = [], {}

    def ensure_div(gid, name=None, stage=None):
        if gid in div_by_group:
            return div_by_group[gid]
        stage = stage or {}
        label = division_name(name)
        if multi_stage and stage.get("name"):
            label = f"{division_name(stage.get('name'))} – {label}"
        d = {
            "id": gid,
            "label": label,
            "stage_type": stage.get("type"),
            "standings": [],
            "rounds": {},
        }
        divisions.append(d)
        div_by_group[gid] = d
        return d

    for g in groups:
        ensure_div(g.get("id"), g.get("name") or f"Division {g.get('number', '?')}", stage_of(g))

    # Classements
    team_div = {}
    for it in raw.get("ranking") or []:
        gid = _id((it.get("ranking") or {}).get("group"))
        d = ensure_div(gid, "Division")
        props = it.get("properties") or {}
        p = it.get("participant") or {}
        if not p.get("id"):
            continue  # place vide (division incomplète) : pas d'équipe à afficher
        pos = it.get("position")
        row = {
            "rank": it.get("rank") or pos,
            "position": pos if pos is not None else 999,
            "team": clean(p.get("name")) or "TBD",
            "team_id": p.get("id"),
            "played": _num(props.get("played")),
            "wins": _num(props.get("wins")),
            "draws": _num(props.get("draws")),
            "losses": losses_with_forfeits(props),
            "forfeits": _num(props.get("forfeits")),
            "score_for": _num(props.get("score_for")),
            "score_against": _num(props.get("score_against")),
            "score_diff": _num(props.get("score_difference")),
            "points": _num(it.get("points")),
        }
        d["standings"].append(row)
        if p.get("id"):
            team_div.setdefault(p["id"], (d["label"], row["rank"]))
    for d in divisions:
        d["standings"].sort(key=lambda r: (r["position"], r["team"].lower()))

    # Matchs
    details = raw.get("match_details") or {}
    best_of, best_of_n = None, None
    for m in matches_raw:
        grp = m.get("group") or {}
        d = ensure_div(_id(grp), grp.get("name") or "Division", stage_by_id.get(_id(m.get("stage"))))
        rnd = m.get("round") or {}
        rkey = rnd.get("id") or rnd.get("number") or "?"
        r = d["rounds"].setdefault(rkey, {
            "number": rnd.get("number") or 0,
            "name": clean(rnd.get("name")) or f"Round {rnd.get('number', '?')}",
            "matches": [],
        })
        sides = []
        for o in sorted(m.get("opponents") or [], key=lambda o: o.get("number") or 0):
            p = o.get("participant") or {}
            sides.append({
                "number": o.get("number"),
                "id": p.get("id"),
                "name": clean(p.get("name")) or "TBD",
                "score": _num(o.get("score")),
                "result": o.get("result"),
                "forfeit": bool(o.get("forfeit")),
            })
        while len(sides) < 2:
            sides.append({"number": None, "id": None, "name": "TBD", "score": None, "result": None,
                          "forfeit": False})

        fmt = ((m.get("settings") or {}).get("format") or {})
        if fmt.get("type") == "best_of" and not best_of:
            n = _num((fmt.get("options") or {}).get("nb_match_sets"))
            n = int(n) if n and 0 < n < 100 else None
            if n:
                best_of = f"Bo{n}"
                best_of_n = n

        maps = []
        det = details.get(m.get("id")) or {}
        for ms in sorted(det.get("matchSets") or [], key=lambda x: x.get("number") or 0):
            key = (ms.get("properties") or {}).get("map")
            by_num = {o.get("number"): o for o in ms.get("opponents") or []}
            s1 = (by_num.get(sides[0]["number"]) or {}).get("score")
            s2 = (by_num.get(sides[1]["number"]) or {}).get("score")
            if key is None and s1 is None and s2 is None:
                continue
            maps.append({
                "key": key,
                "map": map_labels.get(key, pretty_key(key)) if key else "",
                "score1": _num(s1),
                "score2": _num(s2),
            })

        r["matches"].append({
            "id": m.get("id"),
            "number": m.get("number") or 0,
            "status": m.get("status"),
            "status_fr": STATUS_FR.get(m.get("status"), m.get("status") or ""),
            "date": fmt_dt(m.get("scheduledDatetime") or m.get("playedAt"), tz),
            "day": fmt_day(m.get("scheduledDatetime") or m.get("playedAt"), tz),
            "lp_date": fmt_lp_datetime(m.get("scheduledDatetime") or m.get("playedAt"), tz),
            "sides": sides,
            "maps": maps,
            "bo": _num((fmt.get("options") or {}).get("nb_match_sets")) if fmt.get("type") == "best_of" else None,
        })

    for d in divisions:
        rounds = sorted(d["rounds"].values(), key=lambda r: r["number"])
        for r in rounds:
            r["matches"].sort(key=lambda x: x["number"])
        d["rounds"] = rounds

    # une division sans aucune équipe est supprimée
    divisions = [
        d for d in divisions
        if d["standings"] or any(s["id"] for r in d["rounds"] for m in r["matches"] for s in m["sides"])
    ]
    div_order = {d["label"]: i for i, d in enumerate(divisions)}

    # Équipes
    teams = []
    for p in participants:
        extras = []
        for k, v in (p.get("customFieldValues") or {}).items():
            if isinstance(v, (str, int, float)) and clean(v):
                extras.append((pretty_key(k), clean(v)))
        players = [clean(l.get("name")) for l in (p.get("lineup") or []) if clean(l.get("name"))]
        div_label, rank = team_div.get(p.get("id"), (None, None))
        teams.append({
            "name": clean(p.get("name")) or "?",
            "division": div_label,
            "rank": rank,
            "players": players,
            "extras": extras,
        })
    teams.sort(key=lambda x: (div_order.get(x["division"], 999), x["rank"] or 999, x["name"].lower()))

    # Format
    format_lines = []
    for st in stages:
        line = clean(st.get("name")) or f"Phase {st.get('number')}"
        line += " : " + STAGE_TYPE_FR.get(st.get("type"), st.get("type") or "?")
        nb = (st.get("settings") or {}).get("nb_groups")
        n_div = len([g for g in groups if _id(g.get("stage")) == st.get("id")]) or nb
        if n_div:
            line += f" – {n_div} division{'s' if n_div > 1 else ''}"
        format_lines.append(line)
        for calc in (st.get("settings") or {}).get("calculators") or []:
            if calc.get("name") == "match_result_points":
                o = calc.get("options") or {}
                format_lines.append(
                    f"Points : victoire {fmt_num(o.get('win'))}, nul {fmt_num(o.get('draw'))}, "
                    f"défaite {fmt_num(o.get('loss'))}"
                )
    if best_of:
        format_lines.append(f"Matchs en {best_of}")

    reg = t.get("registrationSettings") or {}
    country = t.get("country")
    location = clean(t.get("location"))
    if country:
        location = f"{location} ({country})" if location else country
    tid = _digits(t.get("id"))

    winners = []
    for d in divisions:
        if d["standings"] and any(r["played"] for r in d["standings"]):
            top = d["standings"][0]
            winners.append((d["label"], top["team"], top["points"]))

    played = sum(1 for m in matches_raw if m.get("status") == "completed")

    info = {
        "id": tid,
        "name": clean(t.get("fullName") or t.get("name")) or f"Tournoi {tid}",
        "url": source_of(raw.get("source"))["page"].format(id=tid),
        "source_label": source_of(raw.get("source"))["label"],
        "circuit": clean((t.get("circuit") or {}).get("name")),
        "tier": clean((t.get("circuitTier") or {}).get("name")),
        "region": clean((t.get("circuitRegion") or {}).get("name")),
        "season": clean((t.get("circuitSeason") or {}).get("name")),
        "status": STATUS_FR.get(t.get("status"), t.get("status") or "—"),
        "date_start": fmt_date(t.get("scheduledDateStart")),
        "date_end": fmt_date(t.get("scheduledDateEnd")),
        "organization": clean(t.get("organization")) or "—",
        "location": location or "—",
        "online": t.get("online"),
        "size": t.get("size"),
        "registered": len(participants),
        "team_min": t.get("teamMinSize"),
        "team_max": t.get("teamMaxSize"),
        "registration": REGISTRATION_FR.get(t.get("registrationStatus"), t.get("registrationStatus") or "—"),
        "reg_open": fmt_dt(t.get("registrationOpeningDatetime"), tz),
        "reg_close": fmt_dt(t.get("registrationClosingDatetime"), tz),
        "discord": clean(t.get("discord")),
        "website": clean(t.get("website")),
        "rules_url": clean(reg.get("cguUrl")) if reg.get("cguEnabled") or reg.get("cguUrl") else "",
        "prize": clean(t.get("prize")),
        "description": (t.get("description") or "").replace("\r\n", "\n").strip(),
        "rules": (t.get("rules") or "").replace("\r\n", "\n").strip(),
        "format": format_lines,
        "match_count": len(matches_raw),
        "match_played": played,
        "winners": winners,
        # données brutes utiles pour Liquipedia
        "region_raw": clean((t.get("circuitRegion") or {}).get("name")),
        "available_months": available_months(raw.get("region_leagues"), t),
        "organization_raw": clean(t.get("organization")),
        "country_code": clean(country).upper(),
        "start_iso": _iso_date(t.get("scheduledDateStart")),
        "end_iso": _iso_date(t.get("scheduledDateEnd")),
        "best_of_n": best_of_n,
        "maps_loaded": bool(details),
        "timezone": tz,
    }
    return {"info": info, "teams": teams, "divisions": divisions}


def forfeit_scores(match, bo=None):
    """Forfait = défaite : l'équipe forfait a 0, l'autre le nombre de maps pour gagner (2 en Bo3)."""
    a, b = match["sides"]
    bo = int(bo or match.get("bo") or 3)
    need = (bo if 0 < bo < 100 else 3) // 2 + 1
    return (0 if a["forfeit"] else need), (0 if b["forfeit"] else need)


def score_text(match):
    a, b = match["sides"]
    if a["forfeit"] or b["forfeit"]:
        s1, s2 = forfeit_scores(match)
        return f"{s1} - {s2} (forfait)"
    if a["score"] is None and b["score"] is None:
        return "vs"
    return f"{fmt_num(a['score'])} - {fmt_num(b['score'])}"


def maps_text(match):
    return ", ".join(f"{mp['map'] or '?'} {fmt_num(mp['score1'])}-{fmt_num(mp['score2'])}" for mp in match["maps"])


def info_rows(info):
    """Lignes (libellé, valeur) de la fiche du tournoi."""
    rows = [("Site", info.get("source_label") or SOURCES[DEFAULT_SOURCE]["label"]), ("Statut", info["status"])]
    if info["date_start"] == info["date_end"]:
        rows.append(("Date", info["date_start"]))
    else:
        rows.append(("Dates", f"du {info['date_start']} au {info['date_end']}"))
    circuit = " · ".join(x for x in (info["circuit"], info["region"]) if x)
    if circuit:
        rows.append(("Circuit", circuit))
    if info["season"]:
        rows.append(("Saison", info["season"]))
    rows.append(("Organisateur", info["organization"]))
    mode = "En ligne" if info["online"] else "Sur place (offline)"
    rows.append(("Lieu", f"{info['location']} — {mode}"))
    teams = f"{info['registered']} inscrite{'s' if info['registered'] > 1 else ''}"
    if info["size"]:
        teams += f" / {info['size']} places"
    if info["team_min"] or info["team_max"]:
        teams += f" ({fmt_num(info['team_min'])} à {fmt_num(info['team_max'])} joueurs par équipe)"
    rows.append(("Équipes", teams))
    reg = info["registration"]
    if info["reg_open"] != "—" or info["reg_close"] != "—":
        reg += f" (du {info['reg_open']} au {info['reg_close']})"
    rows.append(("Inscriptions", reg))
    rows.append(("Matchs", f"{info['match_count']} ({info['match_played']} joué{'s' if info['match_played'] > 1 else ''})"))
    if info["prize"]:
        rows.append(("Cashprize", info["prize"]))
    return rows


def link_rows(info):
    rows = [("Page du tournoi", info["url"])]
    for label, key in (("Discord", "discord"), ("Site", "website"), ("Règlement", "rules_url")):
        if info[key]:
            rows.append((label, info[key]))
    return rows


def text_summary(model):
    """Résumé complet en texte brut (onglet « Texte » et export .txt)."""
    info, out = model["info"], []
    out.append(info["name"])
    out.append("=" * len(info["name"]))
    for label, val in info_rows(info):
        out.append(f"{label} : {val}")
    if info["format"]:
        out += ["", "FORMAT"] + [f"  • {l}" for l in info["format"]]
    if info["winners"]:
        out += ["", "VAINQUEURS"]
        out += [f"  {d} : {team} ({fmt_num(pts)} pts)" for d, team, pts in info["winners"]]
    out += ["", "LIENS"] + [f"  {l} : {u}" for l, u in link_rows(info)]

    out += ["", f"ÉQUIPES ({len(model['teams'])})"]
    for t in model["teams"]:
        where = ""
        if t["division"]:
            where = f" — {t['division']}"
            if t["rank"]:
                where += f", {ordinal_fr(t['rank'])}"
        out.append(f"  • {t['name']}{where}")
        for k, v in t["extras"]:
            out.append(f"      {k} : {v}")
        if t["players"]:
            out.append(f"      Joueurs : {', '.join(t['players'])}")

    with_standings = [d for d in model["divisions"] if d["standings"]]
    if with_standings:
        out += ["", "CLASSEMENTS"]
        for d in with_standings:
            w = max([len(r["team"]) for r in d["standings"]] + [6])
            out.append(f"  {d['label']}")
            out.append(f"    {'#':>2}  {'Équipe':<{w}}   J   V   N   D   SP   SC   +/-  Pts")
            for r in d["standings"]:
                out.append(
                    f"    {fmt_num(r['rank']):>2}  {r['team']:<{w}}  {fmt_num(r['played']):>2}  {fmt_num(r['wins']):>2}"
                    f"  {fmt_num(r['draws']):>2}  {fmt_num(r['losses']):>2}  {fmt_num(r['score_for']):>3}"
                    f"  {fmt_num(r['score_against']):>3}  {fmt_diff(r['score_diff']):>4}  {fmt_num(r['points']):>3}"
                )
            out.append("")

    with_matches = [d for d in model["divisions"] if d["rounds"]]
    if with_matches:
        if out[-1] != "":
            out.append("")
        out.append("MATCHS")
        for d in with_matches:
            for r in d["rounds"]:
                out.append(f"  {d['label']} — {r['name']}")
                for m in r["matches"]:
                    a, b = m["sides"]
                    line = f"    {m['date']}  {a['name']}  {score_text(m)}  {b['name']}"
                    if m["maps"]:
                        line += f"   [{maps_text(m)}]"
                    out.append(line)
            out.append("")

    if info["description"]:
        out += ["DESCRIPTION", info["description"], ""]
    if info["rules"]:
        out += ["RÈGLES", info["rules"], ""]
    return "\n".join(out).rstrip() + "\n"


# ---------------------------------------------------------------------------
# Génération de la page Liquipedia
# ---------------------------------------------------------------------------

LIQUIPEDIA_EDIT_URL = "https://liquipedia.net/eva/index.php?title={page}&action=edit&evall=1"

DEFAULT_CONFIG = {
    "_aide": (
        "Correspondances pour la page Liquipedia. Modifie ce fichier, enregistre, puis clique sur "
        "« Regénérer » (pas besoin de relancer le programme). "
        "series / villes : nom de la salle sur competitive.eva.gg (ex. LILLE) -> nom sur Liquipedia. "
        "equipes : nom d'équipe sur competitive.eva.gg -> nom du modèle d'équipe Liquipedia. "
        "joueurs : pseudo (avec ou sans tag) -> nom Liquipedia, si le tag n'est pas bien retiré. "
        "maps : nom de map du site (ex. cliff) -> nom Liquipedia. "
        "points_type accepte {annee} et {page}. "
        "heure_matchs : heure mise sur tous les matchs (ex. 19:40) ; vide = heures du site. "
        "heure_fin : fin de soirée, utilisée pour edate des tableaux de division (ex. 23:00). "
        "contact_liquipedia : ton pseudo Liquipedia, envoyé à Liquipedia quand le programme vérifie les équipes "
        "(Liquipedia demande un contact). "
        "referents : nom de la salle sur competitive.eva.gg (ex. LILLE) -> pseudo du référent de la salle "
        "(ex. @Pseudo), mis au début du message « infos manquantes ». "
        "equipes_par_ville : nom propre à une salle quand deux équipes de villes différentes ont le même nom "
        "(ex. {\"AMIENS\": {\"Up\": \"Up (Amiens)\"}}) ; rempli tout seul par « Préparer un mois ». "
        "preparation_automatique : true = le mois est préparé tout seul quand ses ligues sont terminées. "
        "pause_auto_minutes : pause entre deux villes pendant la préparation automatique. "
        "dossier_pages : dossier où la préparation automatique enregistre les pages (vide = pas d'enregistrement)."
    ),
    "heure_matchs": "19:40",
    "heure_fin": "23:00",
    "series": {"LILLE": "Chti", "MARSEILLE": "13"},
    "villes": {},
    "equipes": {},
    "joueurs": {},
    "maps": {"cliff": "The Cliff", "helios_station": "Helios Station"},
    "points": {
        "1": [100, 85, 70, 55],
        "2": [60, 50, 40, 35],
        "3": [35, 30, 25, 20],
        "4": [20, 15, 10, 5],
    },
    "points_type": "eva{annee}ll{page}",
    "mois_par_split": {
        "1": ["January", "February", "March", "April"],
        "2": ["May", "June", "July", "September"],
        "3": ["October", "November", "December"],
    },
    "liquipediatier": "5",
    "liquipediatiertype": "Monthly",
    "drapeau_joueurs": "",
    "contact_liquipedia": "",
    "referents": {},
    "equipes_par_ville": {},
    "preparation_automatique": True,
    "pause_auto_minutes": 2,
    "dossier_pages": "",
    "assistant_fait": False,
}

MONTHS_EN = ["January", "February", "March", "April", "May", "June", "July",
             "August", "September", "October", "November", "December"]
MONTHS_FR = {"janvier": 1, "fevrier": 2, "février": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
             "juillet": 7, "aout": 8, "août": 8, "septembre": 9, "octobre": 10, "novembre": 11,
             "decembre": 12, "décembre": 12}
MONTHS_EN_LOOKUP = {m.lower(): i for i, m in enumerate(MONTHS_EN, 1)}
COUNTRIES = {"FR": "France", "BE": "Belgium", "ES": "Spain", "DE": "Germany", "RO": "Romania",
             "CH": "Switzerland", "LU": "Luxembourg", "NL": "Netherlands", "IT": "Italy",
             "PT": "Portugal", "GB": "United Kingdom", "US": "United States", "CA": "Canada",
             "AE": "United Arab Emirates", "SA": "Saudi Arabia", "BH": "Bahrain", "QA": "Qatar"}


class ConfigError(Exception):
    pass


def app_dir():
    if getattr(sys, "frozen", False):  # .exe PyInstaller
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


APP_NAME = "EVA Ligue Locale"
APP_VERSION = "2.7"


def data_dir():
    """Dossier des réglages : %APPDATA%\\EVA Ligue Locale sous Windows.
    Il ne bouge pas quand le programme est mis à jour ou reconstruit (le dossier du .exe, lui,
    est remplacé à chaque construction)."""
    base = os.environ.get("APPDATA") if sys.platform.startswith("win") else None
    base = base or os.path.join(os.path.expanduser("~"), ".config")
    path = os.path.join(base, APP_NAME)
    try:
        os.makedirs(path, exist_ok=True)
        return path
    except OSError:
        return app_dir()


DATA_DIR = data_dir()
CONFIG_PATH = os.path.join(DATA_DIR, "liquipedia_config.json")
STATE_PATH = os.path.join(DATA_DIR, "eva_suivi.json")  # dernier mois vu par ville


def migrate_old_files():
    """Reprend les réglages des anciennes versions (fichiers posés à côté du programme)."""
    for name in ("liquipedia_config.json", "eva_suivi.json"):
        new = os.path.join(DATA_DIR, name)
        if os.path.exists(new):
            continue
        old = os.path.join(app_dir(), name)  # pas le dossier parent (Téléchargements…)
        if old == new or not os.path.isfile(old) or os.path.islink(old):
            continue
        try:
            data = read_json_file(old)
        except (OSError, ValueError, RecursionError):
            continue
        if not isinstance(data, dict):
            continue
        try:
            write_json_atomic(new, data)
        except OSError:
            pass


def load_config(path=None):
    """Lit liquipedia_config.json (le crée avec les valeurs par défaut s'il n'existe pas)."""
    path = path or CONFIG_PATH
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if not os.path.exists(path):
        try:
            write_json_atomic(path, DEFAULT_CONFIG)
        except OSError:
            pass
        return cfg
    try:
        user = read_json_file(path)
    except (OSError, ValueError, RecursionError) as e:
        raise ConfigError(f"Le fichier {os.path.basename(path)} n'est pas valide : {e}")
    if not isinstance(user, dict):
        raise ConfigError(f"Le fichier {os.path.basename(path)} n'est pas valide.")
    name = os.path.basename(path)
    for k, v in user.items():
        default = DEFAULT_CONFIG.get(k)
        if isinstance(default, dict):
            if not isinstance(v, dict):
                raise ConfigError(f'Dans {name}, « {k} » doit être une liste de paires entre {{ }}.')
            if k in ("points", "mois_par_split") and not all(isinstance(x, list) for x in v.values()):
                raise ConfigError(f'Dans {name}, chaque valeur de « {k} » doit être une liste entre [ ].')
            if k == "points" and not all(isinstance(n, (int, float)) and not isinstance(n, bool) and 0 <= n <= 1e9
                                         for x in v.values() for n in x):
                raise ConfigError(f'Dans {name}, les « points » doivent être des nombres (ex. [100, 85, 70]).')
            if k == "mois_par_split" and not all(isinstance(m, str) for x in v.values() for m in x):
                raise ConfigError(f'Dans {name}, « mois_par_split » doit contenir des noms de mois entre guillemets.')
            cfg[k].update(v)
        elif isinstance(default, bool) and not isinstance(v, bool):
            word = str(v).strip().lower()
            if word in ("false", "faux", "non", "no", "0", "off", ""):
                cfg[k] = False
            elif word in ("true", "vrai", "oui", "yes", "1", "on"):
                cfg[k] = True
            else:
                raise ConfigError(f'Dans {name}, « {k} » doit valoir true ou false.')
        elif isinstance(default, str) and isinstance(v, (int, float)) and not isinstance(v, bool):
            cfg[k] = str(v)
        elif isinstance(default, str) and not isinstance(v, str):
            raise ConfigError(f'Dans {name}, « {k} » doit être un texte entre guillemets.')
        else:
            cfg[k] = v
    return cfg


def lookup(mapping, key):
    """Cherche une clé dans un dictionnaire sans tenir compte des majuscules."""
    if not key or not isinstance(mapping, dict):
        return None
    if key in mapping:
        return mapping[key]
    low = str(key).strip().lower()
    for k, v in mapping.items():
        if str(k).strip().lower() == low:
            return v
    return None


def merge_names(*groups):
    """Noms sans doublons, sans tenir compte des majuscules (« METZ » et « metz » = une seule salle) ;
    le premier groupe (noms du site) l'emporte."""
    seen = {}
    for group in groups:
        for name in group or ():
            name = clean(name)
            if name and name.lower() not in seen:
                seen[name.lower()] = name
    return sorted(seen.values(), key=str.lower)


def drop_key(mapping, key):
    """Enlève une clé d'un dictionnaire sans tenir compte des majuscules."""
    for k in [k for k in mapping if str(k).strip().lower() == str(key).strip().lower()]:
        del mapping[k]


def title_case(s):
    return re.sub(r"[^\W\d_]+", lambda m: m.group(0).capitalize(), (s or "").lower())


def ordinal_en(n):
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def day_en(iso):
    """'2026-10-27' -> 'October 27th, 2026'"""
    d = datetime.strptime(iso, "%Y-%m-%d")
    return f"{MONTHS_EN[d.month - 1]} {ordinal_en(d.day)}, {d.year}"


def month_from_name(name):
    for word in re.findall(r"[^\W\d_]+", (name or "").lower()):
        if word in MONTHS_FR:
            return MONTHS_FR[word]
        if word in MONTHS_EN_LOOKUP:
            return MONTHS_EN_LOOKUP[word]
    return None


def stable_id(*parts):
    """ID de Matchlist de 10 caractères, toujours le même pour une même division."""
    alphabet = string.ascii_letters + string.digits
    h = int(hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest(), 16)
    out = []
    for _ in range(10):
        h, r = divmod(h, len(alphabet))
        out.append(alphabet[r])
    return "".join(out)


def division_number(label, index):
    m = re.search(r"(\d+)\s*$", label or "")
    return int(m.group(1)) if m else index + 1


WK_REPLACE = str.maketrans({
    "|": "/", "{": "(", "}": ")", "[": "(", "]": ")", "<": "(", ">": ")", "=": "-", '"': "'",
})


def wk(s):
    """Texte venant du site, rendu sans danger dans le wikitext Liquipedia.

    Un nom d'équipe, de joueur ou de division ne doit pas pouvoir ajouter de modèle ({{…}}),
    de lien ([[…]] / [http…]), de HTML (<…>), de signature (~~~~), de mot magique (__NOTOC__)
    ni casser un paramètre (| et =)."""
    s = re.sub(r"[\x00-\x1f\x7f  ]+", " ", BIDI_RE.sub("", str(s)))  # retours à la ligne, contrôle, inversion de texte
    s = s.translate(WK_REPLACE)
    s = re.sub(r"~{3,}", "~", s)
    s = re.sub(r"_{2,}", "_", s)
    s = re.sub(r"'{2,}", "'", s)  # gras / italique
    s = re.sub(r"&(?=#?\w+;)", "&amp;", s)  # entités HTML
    s = re.sub(r"(?i)\b(?:https?|ftp|mailto|irc|news)://", lambda m: m.group(0).replace("://", ":/ /"), s)
    return re.sub(r"\s+", " ", s).strip()


def wk_title(s):
    """Morceau de nom de page : en plus de wk(), pas de / (sous-page) ni de # (ancre)."""
    return wk(s).replace("/", "-").replace("#", "").strip() or "Unknown"


def wk_comment(s):
    """Texte dans un commentaire <!-- … --> : pas de « -- »."""
    return re.sub(r"-{2,}", "-", wk(s))


def _v(x):
    return "" if x is None else fmt_num(x)


def match_block(key, m, team, map_name, bo):
    """Un match au format {{Match ... {{Map ...}} ...}} utilisé sur Liquipedia EVA."""
    a, b = m["sides"]
    forfeit = a["forfeit"] or b["forfeit"]
    finished = m["status"] == "completed" or forfeit
    no_maps = finished and not forfeit and not m["maps"]
    ff_scores = forfeit_scores(m, bo) if forfeit else None
    out = [f"|{key}={{{{Match"]
    for i, side in enumerate((a, b), 1):
        if forfeit:  # forfait = défaite (0 - 2 en Bo3)
            score = f"|score={ff_scores[i - 1]}"
        elif no_maps:
            score = f"|score={_v(side['score'])}"
        else:
            score = ""
        out.append(f"  |opponent{i}={{{{TeamOpponent|{wk(team(side['name']))}{score}}}}}")
    if forfeit:
        pass  # pas de maps jouées
    elif m["maps"]:  # pas de maps connues -> aucune ligne de map
        slots = max(bo or 3, len(m["maps"])) if finished else len(m["maps"])
        for i in range(slots):
            mp = m["maps"][i] if i < len(m["maps"]) else None
            out.append(f"  |map{i + 1}={{{{Map")
            if mp:
                s1, s2 = mp["score1"], mp["score2"]
                winner = ""
                if s1 is not None and s2 is not None and s1 != s2:
                    winner = 1 if s1 > s2 else 2
                out.append(f"    |map={wk(map_name(mp))}|winner={winner}")
                out.append(f"    |score1={_v(s1)}|score2={_v(s2)}")
            else:
                out.append("    |map=|finished=skip")
            out.append("  }}")
    out.append(f"|finished={'true' if finished else ''}")
    out.append(f"|date={m['lp_date']}")
    out.append("}}")
    return out


EN_TERMS = [
    (r"\bpetite finale\b", "Third Place Match"),
    (r"\bgrande finale\b", "Grand Final"),
    (r"\bdemi[- ]?finales?\b", "Semifinals"),
    (r"\bquarts? de finale\b", "Quarterfinals"),
    (r"\bhuiti[èe]mes? de finale\b", "Round of 16"),
    (r"\bfinale\b", "Final"),
    (r"\b(?:tour|journ[ée]e|manche|ronde)\b", "Round"),
    (r"\bphase\b", "Stage"),
]


def to_english(s):
    """Traduit les libellés français du site (rounds, phases) pour Liquipedia."""
    s = division_name(s)
    for pattern, repl in EN_TERMS:
        s = re.sub(pattern, repl, s, flags=re.I)
    return s


# Tag d'équipe devant un pseudo : « VTXxLastro », « VTX Lastro », « VTX | Lastro », « [VTX] Lastro »…
TAG_RE = re.compile(
    r"^[\[(]?(?P<tag>[A-Za-z0-9]{2,6})[\])]?"
    r"(?:\s*[|_\-.:/·•]\s*|\s+|x(?=[A-Z0-9])|(?<=[\])]))"
    r"(?P<rest>\S.*)$"
)


# Texte entre parenthèses : « Lenny (ABSCENT, Tournoi à 3 joueurs) » -> « Lenny »
PAREN_RE = re.compile(r"\s*\([^)]*\)|\s*\([^)]*$")
# Tag sûr, retiré même pour un seul joueur : « WTXxEtienne », « SRDx2023 », « VTX | Leo », « [VTX] Leo »
SOLO_TAG_RE = re.compile(
    r"^(?:\[(?P<t1>[^\]]{1,8})\]\s*|(?P<t2>[A-Z0-9]{2,5})(?:x(?=[A-Z0-9])|\s*[|_.:/·•]\s*))(?P<rest>\S.*)$"
)


def clean_player(name):
    """Pseudo sans texte entre parenthèses ni tag d'équipe sûr. Retourne (pseudo, tag retiré ou None)."""
    s = PAREN_RE.sub("", name).strip() or re.sub(r"[()]", "", name).strip()
    m = SOLO_TAG_RE.match(s)
    if m and m.group("rest").strip():
        return m.group("rest").strip(), (m.group("t1") or m.group("t2")).strip().lower()
    return s, None


def strip_player_tags(players):
    """Enlève le texte entre parenthèses et le tag d'équipe devant les pseudos.

    Les tags collés en majuscules (« WTXxEtienne ») ou avec un séparateur (« VTX | Leo »)
    sont toujours retirés. Les autres formes (« vtx leo ») ne le sont que si le même tag
    est présent chez au moins 2 joueurs de l'équipe (et au moins la moitié), pour ne pas
    abîmer un vrai pseudo comme « MaxPower ».
    """
    first = [clean_player(p) for p in players]
    names = [n for n, _ in first]
    cands = []  # (tag, pseudo sans tag, déjà retiré ?)
    for name, solo_tag in first:
        if solo_tag:
            cands.append((solo_tag, name, True))
            continue
        m = TAG_RE.match(name)
        cands.append((m.group("tag").lower(), m.group("rest").strip(), False) if m else (None, name, False))
    counts = {}
    for tag, _, _ in cands:
        if tag:
            counts[tag] = counts.get(tag, 0) + 1
    team_tag = None
    if counts:
        tag, n = max(counts.items(), key=lambda kv: kv[1])
        if n >= 2 and n * 2 >= len(players):
            team_tag = tag
    return [rest if (solo or (tag == team_tag and team_tag and rest)) else name
            for (tag, rest, solo), name in zip(cands, names)]


def long_lp_date(lp):
    """'2026-10-27 - 19:40 {{Abbr/CET}}' -> 'October 27, 2026 - 19:40 {{Abbr/CET}}'"""
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})(.*)$", lp or "")
    if not m:
        return lp or ""
    year, month, day, rest = m.groups()
    return f"{MONTHS_EN[int(month) - 1]} {int(day)}, {year}{rest}"


def bg_ranges(statuses):
    """['stay', 'stay', 'stay', 'down'] -> '1-3=stay, 4=down' (paramètre |bg= de GroupStandings)."""
    parts, i = [], 0
    while i < len(statuses):
        j = i
        while j + 1 < len(statuses) and statuses[j + 1] == statuses[i]:
            j += 1
        parts.append(f"{i + 1}={statuses[i]}" if i == j else f"{i + 1}-{j + 1}={statuses[i]}")
        i = j + 1
    return ", ".join(parts)


def group_table(d, num, max_num, team, sdate="", edate="", matchgroup=""):
    """Tableau {{GroupStandings}} d'une division (remplace {{GroupTableLeague}}, obsolète).
    Il lit les matchs du Matchlist de la division grâce à |matchgroups=."""
    names = [r["team"] for r in d["standings"]]
    if not names:  # pas encore de classement : équipes dans l'ordre des matchs
        for r in d["rounds"]:
            for m in r["matches"]:
                for s in m["sides"]:
                    if s["name"] != "TBD" and s["name"] not in names:
                        names.append(s["name"])
    n = len(names)
    statuses = []
    for i in range(1, n + 1):
        if i == 1 and num > 1:
            statuses.append("up")
        elif i == n and n > 1 and num < max_num:
            statuses.append("down")
        else:
            statuses.append("stay")
    label = d["label"]
    # même format que les pages EVA déjà publiées (ex. League_Local/2026/Lille/September) :
    # les équipes et les dates viennent du Matchlist (|matchgroups=) ; sdate/edate ne sont plus écrits
    out = [f'<section begin="{label}" />', "{{GroupStandings", f"|title={label}|width=400px"]
    if statuses:
        out.append(f"|bg={bg_ranges(statuses)}")
    out.append("|tiebreakers={{Json|points|gamediff|ml.points}}")
    if matchgroup:
        out.append(f"|matchgroups={matchgroup}")
    out += ["}}", f'<section end="{label}" />']
    return out


def liquipedia_page(model, cfg, month_override=None):
    """Construit la page Liquipedia. Retourne (nom de la page, wikitext, remarques).

    month_override : mois choisi à la main (« October »…) à la place du mois détecté.
    """
    info, notes = model["info"], []
    region = info["region_raw"]
    org_city = re.sub(r"^\s*EVA\s+", "", info.get("organization_raw") or "") if re.match(r"\s*EVA\s", info.get("organization_raw") or "") else ""
    city = wk_title(lookup(cfg.get("villes"), region) or title_case(region) or org_city or "City")
    series_short = wk_title(lookup(cfg.get("series"), region) or lookup(cfg.get("series"), city) or city)
    series = f"{series_short} League"
    if not lookup(cfg.get("series"), region) and not lookup(cfg.get("series"), city):
        notes.append(f"Série « {series} » devinée à partir de la salle {region or '?'}. Si le nom est différent, "
                     f"mets-le dans Fichier > Réglages > Villes (colonne Série).")

    if month_override in MONTHS_EN:
        month_n = MONTHS_EN.index(month_override) + 1
    else:
        month_n = month_from_name(info["name"])
        if not month_n and info["start_iso"]:
            month_n = int(info["start_iso"][5:7])
            notes.append("Pas de mois dans le nom du tournoi : le mois vient de la date de début. "
                         "Change-le avec le menu « Mois » si besoin.")
    month = MONTHS_EN[month_n - 1] if month_n else "Month"
    year = info["start_iso"][:4] or str(datetime.now().year)
    split_m = re.search(r"S(\d+)", info["season"] or "", re.I)
    split = split_m.group(1) if split_m else None

    page = f"League_Local/{year}/{city}/{month}"
    title = f"{series} - {month}"
    points_type = wk(str(cfg.get("points_type") or "").replace("{annee}", year).replace("{page}", city.replace(" ", "")))
    flag = str(cfg.get("drapeau_joueurs") or info["country_code"] or "fr").strip().lower()
    if not re.fullmatch(r"[a-z]{2,3}", flag):
        flag = "fr"
    country = wk(COUNTRIES.get(info["country_code"], info["country_code"] or "France"))
    organizer = wk(info["organization_raw"] or f"EVA {city}")

    def team(name):
        return team_lp_name(cfg, name, region)

    map_cfg = cfg.get("maps") or {}

    def map_name(mp):  # map inconnue -> vide
        return lookup(map_cfg, mp.get("key")) or lookup(map_cfg, mp.get("map")) or mp.get("map") or ""

    def player(name, stripped):
        return lookup(cfg.get("joueurs"), name) or lookup(cfg.get("joueurs"), stripped) or stripped

    # heure des matchs : toutes les LL commencent vers 19:40 (réglable dans heure_matchs)
    match_time = str(cfg.get("heure_matchs") or "").strip()
    if match_time and not re.fullmatch(r"\d{1,2}:\d{2}", match_time):
        notes.append(f'"heure_matchs" must look like 19:40 (got "{match_time}"): the site times were used.')
        match_time = ""
    if match_time:
        match_time = f"{int(match_time.split(':')[0]):02d}:{match_time.split(':')[1]}"

    def with_time(m):
        if match_time and m["day"]:
            return dict(m, lp_date=fixed_lp_datetime(m["day"], match_time, info.get("timezone")))
        return m

    # divisions avec libellés en anglais ; seulement les équipes et matchs réels
    divs = []
    for d in model["divisions"]:
        standings = [r for r in d["standings"] if r.get("team_id")]
        rounds = []
        for r in d["rounds"]:
            matches = [with_time(m) for m in r["matches"] if all(s.get("id") for s in m["sides"])]
            if matches:
                rounds.append(dict(r, name=wk(to_english(r["name"])), matches=matches))
        if standings or rounds:  # division sans équipe -> supprimée
            divs.append(dict(d, label=wk(to_english(d["label"])), standings=standings, rounds=rounds))
    div_day = {}
    for d in divs:
        days = sorted({m["day"] for r in d["rounds"] for m in r["matches"] if m["day"]})
        div_day[d["id"]] = days[-1] if days else ""
    div_start = {}  # heure du 1er match de chaque division, au format Liquipedia
    for d in divs:
        starts = sorted(m["lp_date"] for r in d["rounds"] for m in r["matches"] if m["lp_date"])
        div_start[d["id"]] = starts[0] if starts else ""
    end_time = str(cfg.get("heure_fin") or "").strip()
    if end_time and not re.fullmatch(r"\d{1,2}:\d{2}", end_time):
        notes.append(f'"heure_fin" must look like 23:00 (got "{end_time}"): edate was left empty.')
        end_time = ""
    if end_time:
        end_time = f"{int(end_time.split(':')[0]):02d}:{end_time.split(':')[1]}"
    div_end = {}  # fin de soirée de chaque division (edate du tableau)
    for d in divs:
        day = div_day.get(d["id"])
        div_end[d["id"]] = fixed_lp_datetime(day, end_time, info.get("timezone")) if day and end_time else ""

    L = [f"{{{{DISPLAYTITLE:{title}}}}}", "{{Tabs static"]
    for i in (1, 2, 3):
        L.append(f"|name{i}=Split {i}|link{i}=League_Local/{year}/Rankings/{city}/Split_{i}")
    L.append("}}")
    months = [wk_title(mo) for mo in ((cfg.get("mois_par_split") or {}).get(str(split)) or [])]
    if month not in months:
        months.append(month)
    L.append("{{Tabs static")
    for i, mo in enumerate(months, 1):
        L.append(f"|name{i}={mo}|link{i}=League_Local/{year}/{city}/{mo}")
    L.append("}}")

    L += [
        "{{Infobox league",
        f"|liquipediatier={wk(cfg.get('liquipediatier', '5'))}|liquipediatiertype={wk(cfg.get('liquipediatiertype', 'Monthly'))}",
        f"|name={title}",
        f"|shortname={title}",
        f"|tickername={title}",
        f"|image={series} allmode.png",
        f"|icon={series} allmode.png",
        f"|series={series}",
        f"|organizer={organizer}",
        "|organizer2=EVA",
        f"|type={'Online' if info['online'] else 'Offline'}",
        f"|country={country}",
        f"|city={city}",
        f"|venue={organizer}",
        f"|sdate={info['start_iso']}",
        f"|edate={info['end_iso']}",
        f"|bracket={info['url']}",
        f"|team_number={info['registered']}",
        "}}",
        "",
        "==Format==",
        "* '''Date:'''",
    ]
    for idx in reversed(range(len(divs))):
        d = divs[idx]
        when = day_en(div_day[d["id"]]) if div_day[d["id"]] else "TBD"
        L.append(f"** {d['label']} - ''{when}''")
    if not divs:
        L.append("** ''TBD''")
    L += ["* '''Round Robin:'''", f"** All Matches are {{{{Abbr/Bo{info['best_of_n'] or 3}}}}}", ""]

    # Prize pool (points par place)
    L.append("==Prize Pool==")
    prize_divs = [d for d in divs if d["standings"]]
    if prize_divs:
        L.append("{{box|start|padding=2em}}")  # divisions côte à côte
    for i, d in enumerate(prize_divs):
        num = division_number(d["label"], i)
        pts = list((cfg.get("points") or {}).get(str(num)) or [])
        if i:
            L.append("{{box|break|padding=2em}}")
        # import=false : Liquipedia ne remplace pas ces places par celles des tableaux de la page
        L += [f"==={d['label']}===", f"{{{{TeamPrizePool|prizesummary=false|points1={points_type}|import=false"]
        for place, r in enumerate(d["standings"], 1):  # seulement les équipes de la division
            p = pts[place - 1] if place - 1 < len(pts) else ""
            w, l, dr = r["wins"] or 0, r["losses"] or 0, r["draws"] or 0
            wdl = f"{w}/{dr}/{l}" if dr else f"{w}/{l}"
            opp = f"{{{{Opponent|{wk(team(r['team']))}|wdl={wdl}|date={div_day.get(d['id'], '')}}}}}"
            L.append(f"|{{{{Slot|place={place}|points={wk(p)}|{opp}}}}}")
        L.append("}}")
    if prize_divs:
        L.append("{{box|end|padding=2em}}")
    L.append("")

    # Participants
    L += ["==Participants==", "{{TeamParticipants"]
    for t in model["teams"]:
        L.append(f"|{{{{Opponent|{wk(team(t['name']))}")
        if t["players"]:
            L.append("   |players={{Persons")
            for p, short in zip(t["players"], strip_player_tags(t["players"])):
                L.append(f"    |{{{{Person|{wk(player(p, short))}|flag={flag}}}}}")
            L.append("   }}")
        L.append("}}")
    L += ["}}", ""]

    # Résultats : un Matchlist par division
    match_divs = [d for d in divs if d["rounds"]]
    if match_divs:
        L.append("==Results==")
        if not info["maps_loaded"] and info["match_played"]:
            notes.append("Le détail des maps n'a pas été chargé : coche « Détail des maps » et recharge.")
        nums = [division_number(d["label"], i) for i, d in enumerate(divs)]
        max_num = max(nums) if nums else 1
        # une colonne par division (tableau puis matchs), les divisions côte à côte
        L.append("{{box|start|padding=2em}}")
        for i, d in enumerate(match_divs):
            num = division_number(d["label"], divs.index(d))
            if i:
                L += ["{{box|break|padding=2em}}", ""]
            L.append(f"==={d['label']}===")
            matchlist_id = stable_id(info['id'], str(d['id']))
            L += group_table(d, num, max_num, team, div_start.get(d["id"], ""), div_end.get(d["id"], ""), matchlist_id)
            L.append(f"{{{{Matchlist|id={matchlist_id}|title={d['label']} Matches|width=400px"
                     f"|section={d['label']}|matchsection={d['label']}|collapsed=0")
            n = 0
            for r in d["rounds"]:
                L.append(f"<!-- {wk_comment(r['name'])} -->")
                for k, m in enumerate(r["matches"]):
                    n += 1
                    if k == 0:
                        L.append(f"|M{n}header={r['name']}")
                    L += match_block(f"M{n}", m, team, map_name, info["best_of_n"])
            L.append("}}")
        L += ["{{box|end|padding=2em}}", ""]

    L += ["==References==", "{{Reflist}}", ""]
    return page, "\n".join(L), notes


# ---------------------------------------------------------------------------
# Page de classement d'un split et préparation de tout un mois
# ---------------------------------------------------------------------------

def page_identity(info, cfg):
    """Ville, série, année et split d'une ligue, calculés comme dans liquipedia_page
    (pour que les noms de pages et le nom du classement soient les mêmes)."""
    region = info.get("region_raw") or ""
    org = info.get("organization_raw") or ""
    org_city = re.sub(r"^\s*EVA\s+", "", org) if re.match(r"\s*EVA\s", org) else ""
    city = wk_title(lookup(cfg.get("villes"), region) or title_case(region) or org_city or "City")
    series_short = wk_title(lookup(cfg.get("series"), region) or lookup(cfg.get("series"), city) or city)
    year = (info.get("start_iso") or "")[:4] or str(datetime.now().year)
    split_m = re.search(r"S(\d+)", info.get("season") or "", re.I)
    flag = str(cfg.get("drapeau_joueurs") or info.get("country_code") or "fr").strip().lower()
    return {
        "city": city,
        "series": f"{series_short} League",
        "year": year,
        "split": split_m.group(1) if split_m else None,
        "points_type": wk(str(cfg.get("points_type") or "").replace("{annee}", year)
                          .replace("{page}", city.replace(" ", ""))),
        "organizer": wk(org or f"EVA {city}"),
        "country": wk(COUNTRIES.get(info.get("country_code"), info.get("country_code") or "France")),
        "flag": flag if re.fullmatch(r"[a-z]{2,3}", flag) else "fr",
        "online": info.get("online"),
    }


def league_month(lg):
    """Numéro du mois d'une ligue (nom « … - NOVEMBRE », sinon date de début)."""
    m = month_from_name(lg.get("name"))
    if not m and re.match(r"\d{4}-\d{2}", lg.get("start") or ""):
        m = int(lg["start"][5:7])
    return m


def league_year(lg):
    return league_sort_key(lg)[0]


def league_finished(lg):
    return lg.get("status") in (STATUS_FR["completed"], STATUS_FR["archived"], "completed", "archived")


def split_leagues(city, league):
    """Les ligues du même split (même saison, même année) d'une ville, dans l'ordre des mois."""
    year = league_year(league)
    same = [lg for lg in city.get("leagues") or []
            if lg.get("season") == league.get("season") and league_year(lg) == year and league_month(lg)]
    if not any(lg["id"] == league["id"] for lg in same):
        same.append(league)
    return sorted(same, key=league_sort_key)


def model_team_names(model, cfg):
    """{nom sur le site: nom utilisé dans la page} pour toutes les équipes d'une ligue."""
    region = model["info"].get("region_raw") or ""
    names = [t["name"] for t in model["teams"]]
    for d in model["divisions"]:
        names += [r["team"] for r in d["standings"] if r.get("team_id")]
        names += [s["name"] for r in d["rounds"] for m in r["matches"] for s in m["sides"] if s.get("id")]
    out = {}
    for n in names:
        if n and n not in out:
            out[n] = wk(team_lp_name(cfg, n, region))
    return out


def ranking_pbg(position, n_divs):
    """Couleur d'une place du classement : 1re division up, 2e stay, dernières down."""
    if n_divs <= 1:
        return "stay"
    k = min((position - 1) // 4 + 1, n_divs)
    if k == 1:
        return "up"
    if k == n_divs:
        return "down"
    return "stay" if k == 2 else "staydown"


def ranking_page(months, cfg, region_id=""):
    """Page de classement d'un split : League_Local/<année>/Rankings/<ville>/Split_<n>.

    months : une entrée par mois du split, dans l'ordre, {"league": ligue du site, "model": modèle chargé
    ou None si le mois n'a pas encore commencé}. Retourne (nom de la page, wikitext, remarques)."""
    notes = []
    loaded = [e for e in months if e.get("model")]
    if not loaded:
        raise ValueError("Aucun mois chargé pour ce split.")
    ident = page_identity(loaded[-1]["model"]["info"], cfg)
    city, series, year = ident["city"], ident["series"], ident["year"]
    split = ident["split"]
    if not split:
        split = "1"
        notes.append("Pas de numéro de split dans la saison sur le site : Split 1 utilisé.")
    split_keys = sorted(int(k) for k in (cfg.get("mois_par_split") or {}) if str(k).isdigit()) or [1, 2, 3]
    last_split = int(split) >= max(split_keys)
    title = f"{series} - Split {split}" + (" - Off season" if last_split else "")
    page = f"League_Local/{year}/Rankings/{city}/Split_{split}"

    region = loaded[-1]["model"]["info"].get("region_raw") or ""

    def team(name):
        return wk(team_lp_name(cfg, name, region))

    def player(name, stripped):
        return wk(lookup(cfg.get("joueurs"), name) or lookup(cfg.get("joueurs"), stripped) or stripped)

    # mois du split (nom anglais), terminés ou non
    entries = []
    for e in months:
        n = league_month(e["league"])
        if n:
            entries.append({"month": MONTHS_EN[n - 1], "n": n, "finished": league_finished(e["league"]),
                            "model": e.get("model")})
    entries.sort(key=lambda x: x["n"])
    all_finished = bool(entries) and all(x["finished"] for x in entries)

    # cumul des points (mêmes points que le Prize Pool de chaque mois) et joueurs de chaque équipe
    pts_cfg = cfg.get("points") or {}
    teams, players = {}, {}
    for e in reversed(entries):  # ordre par défaut : celui du mois le plus récent
        model = e["model"]
        if not model:
            continue
        for tm in model["teams"]:
            teams.setdefault(team(tm["name"]).lower(), {"name": team(tm["name"]), "points": 0, "order": len(teams)})
    for e in entries:
        model = e["model"]
        if not model:
            continue
        divs = [d for d in model["divisions"] if any(r.get("team_id") for r in d["standings"])]
        for i, d in enumerate(divs):
            pts = list(pts_cfg.get(str(division_number(d["label"], i))) or [])
            for place, r in enumerate([r for r in d["standings"] if r.get("team_id")], 1):
                t = teams.setdefault(team(r["team"]).lower(), {"name": team(r["team"]), "points": 0,
                                                              "order": len(teams)})
                if e["finished"] and place <= len(pts):
                    t["points"] += _num(pts[place - 1]) or 0
        for tm in model["teams"]:
            lst = players.setdefault(team(tm["name"]).lower(), [])
            for p, short in zip(tm["players"], strip_player_tags(tm["players"])):
                name = player(p, short)
                if name and name.lower() not in (x.lower() for x in lst):
                    lst.append(name)
    ranking = sorted(teams.values(), key=lambda t: (-t["points"], t["order"]))
    last_model = loaded[-1]["model"]
    n_divs = max(1, len([d for d in last_model["divisions"] if any(r.get("team_id") for r in d["standings"])]))
    n_rows = max(len(ranking), n_divs * 4)

    # dates du split : 1er jour du premier mois -> dernier jour du dernier mois
    yi = int(year) if year.isdigit() else datetime.now().year
    sdate = f"{yi}-{entries[0]['n']:02d}-01" if entries else ""
    edate = (f"{yi}-{entries[-1]['n']:02d}-{calendar.monthrange(yi, entries[-1]['n'])[1]:02d}"
             if entries else "")

    L = [f"{{{{DISPLAYTITLE:{title}}}}}", "{{Tabs static"]
    for i in split_keys:
        L.append(f"|name{i}=Split {i}|link{i}=League_Local/{year}/Rankings/{city}/Split_{i}")
    L += ["}}", "{{Tabs static"]
    for i, e in enumerate(entries, 1):
        L.append(f"|name{i}={e['month']}|link{i}=League_Local/{year}/{city}/{e['month']}")
    L.append("}}")
    bracket = (f"https://competitive.eva.gg/fr/circuit/{LL_CIRCUIT_ID}/competitions/region/{region_id}"
               if _digits(region_id) else "")
    L += [
        "{{Infobox league",
        f"|liquipediatier={wk(cfg.get('liquipediatier', '5'))}",
        "|highlighted=",
        "|publishertier=",
        f"|name={title}",
        f"|shortname={title}",
        f"|tickername={title}",
        f"|image={series} allmode.png",
        f"|icon={series} allmode.png",
        f"|series={series}",
        f"|organizer={ident['organizer']}",
        "|organizer2=EVA",
        "|sponsor=",
        "|prizepool=",
        "|localcurrency=",
        "|prizepoolusd=",
        f"|type={'Online' if ident['online'] else 'Offline'}",
        f"|country={ident['country']}",
        f"|city={city}",
        f"|venue={ident['organizer']}",
        "|format=",
        f"|sdate={sdate}",
        f"|edate={edate}",
        "|patch=",
        f"|bracket={bracket}",
        "|web=",
        f"|team_number={len(ranking)}",
        "|previous=",
        "|next=",
        "}}",
        "",
        "==Format==",
    ]
    if last_split:
        L.append(f"* Seeding for {series} {yi + 1}.")
    else:
        L.append(f"* Seeding for {series} - Split {int(split) + 1}.")
        notes.append("Vérifie la ligne Format : elle est écrite pour un split qui n'est pas le dernier de l'année.")
    L.append("")

    # Prize Pool : rempli quand tous les mois du split sont terminés
    L += ["==Prize Pool==", "{{TeamPrizePool|cutafter=4|prizesummary=false"]
    if all_finished:
        months_cfg = cfg.get("mois_par_split") or {}
        if last_split:
            n_year, n_month = yi + 1, (months_cfg.get(str(min(split_keys))) or ["January"])[0]
        else:
            n_year, n_month = yi, (months_cfg.get(str(int(split) + 1)) or ["Month"])[0]
        n_month = wk_title(n_month)
        L.append("|tournament1=#Standings")
        for k in range(1, n_divs + 1):
            L.append(f"|qualifies{k}=League_Local/{n_year}/{city}/{n_month}"
                     f"|qualifies{k}name={n_month} {n_year} - Div{k}")
        for place, t in enumerate(ranking, 1):
            k = min((place - 1) // 4 + 1, n_divs)
            L.append(f"|{{{{Slot|place={place}|qualified{k}=y|{{{{Opponent|{t['name']}}}}}}}}}")
    else:
        L += ["|{{Slot|{{Opponent|}}}}"] * len(ranking)
    L += ["}}", ""]

    # Participants : toutes les équipes du split avec leurs joueurs
    L += ["==Participants==", "{{TeamParticipants"]
    for t in ranking:
        L.append(f"|{{{{Opponent|{t['name']}")
        lst = players.get(t["name"].lower()) or []
        if lst:
            L.append("   |players={{Persons")
            L += [f"    |{{{{Person|{p}|flag={ident['flag']}}}}}" for p in lst]
            L.append("   }}")
        L.append("}}")
    L += ["}}", ""]

    # Classement : calculé par Liquipedia à partir des points de chaque mois
    L += ["=={{Stage|Standings}}==", "{{box|start|padding=1em}}", "{{RankingsTable",
          f"|ranking-name={ident['points_type']}", "<!--HISTORICAL-->", "|stage-btn-width=125",
          "|historical=true"]
    for i, e in enumerate(entries, 1):
        L += [f"|stage{i}name={e['month']}", f"|stage{i}cutoff={i}"]
    L += [f"|current-stage={len(entries) + 1}", "<!--END OF HISTORICAL-->", "<!--SETUP-->"]
    if any(e["finished"] for e in entries):
        L.append("|started=true")
    if all_finished:
        L.append("|finished=true")
    L += ["|unique=", "|cutafter=99", "<!--END OF SETUP-->"]
    for i, e in enumerate(entries, 1):
        L += [f"|tournament{i}={series} - {e['month']}",
              f"|tournament{i}name=[[League_Local/{year}/{city}/{e['month']}|{e['month']}]]",
              f"|tournament{i}finished={'true' if e['finished'] else 'false'}"]
    L.append("")
    for place, t in enumerate(ranking, 1):
        bg = ranking_pbg(place, n_divs) if all_finished else ""
        L.append(f"|team{place}={{{{RankingsTableRow|{t['name']}|bg={bg}}}}}")
    for place in range(1, n_rows + 1):
        L.append(f"|pbg{place}={ranking_pbg(place, n_divs)}")
    L += [
        "<!-- DO NOT TOUCH THIS SECTION -->",
        f"|concept=Prizepoint_subobjects_ll_{year}",
        "|header-height=120",
        "|limit={{{limit|}}}",
        "|minified={{{minified|}}}",
        "|custom-header={{{custom-header|}}}",
        "|width={{{width|}}}",
        "|extra={{{extra|}}}",
        "}}",
        "{{box|end}}",
        "",
        "==References==",
        "{{Reflist}}",
        "",
    ]
    if not all_finished:
        notes.append("Le split n'est pas fini : places du Prize Pool et couleurs des équipes laissées vides.")
    return page, "\n".join(L), notes


def prepare_city_pages(city, league, cfg, with_maps=True, progress=None):
    """Prépare la page du mois d'une ville et la page de classement de son split.
    Seuls les mois commencés sont chargés ; les autres mois du split ne coûtent aucune requête."""
    def step(msg):
        if progress:
            progress(f"{city['name']} : {msg}")

    source = league.get("source", DEFAULT_SOURCE)
    raw = fetch_raw(league["id"], with_maps, step, source=source, with_region=False)
    model = build_model(raw)
    page, text, notes = liquipedia_page(model, cfg)
    names = model_team_names(model, cfg)

    months = []
    for lg in split_leagues(city, league):
        if lg["id"] == league["id"]:
            months.append({"league": lg, "model": model})
        elif lg.get("status") in (STATUS_FR["pending"], "pending"):
            months.append({"league": lg, "model": None})  # pas encore joué : rien à charger
        else:
            step(f"classement, {lg['name']}…")
            other = build_model(fetch_raw(lg["id"], False, None, source=lg.get("source", source),
                                          with_region=False))
            months.append({"league": lg, "model": other})
            names.update(model_team_names(other, cfg))
    r_page, r_text, r_notes = ranking_page(months, cfg, city.get("id") or league.get("region_id") or "")
    return {"city": city["name"], "league": league, "page": page, "text": text, "notes": notes,
            "rank_page": r_page, "rank_text": r_text, "rank_notes": r_notes, "teams": names,
            "model": model, "url": model["info"]["url"], "months": months,
            "region": model["info"].get("region_raw") or city["name"],
            "region_id": city.get("id") or league.get("region_id") or "",
            "city_display": page_identity(model["info"], cfg)["city"]}


MONTHS_FR_NAMES = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre",
                   "octobre", "novembre", "décembre"]


def league_url(lg):
    """Lien de la ligue sur le site (competitive.eva.gg ou play.toornament.com)."""
    lid = _digits(lg.get("id"))
    return source_of(lg.get("source"))["page"].format(id=lid) if lid else ""


def region_url(region_id):
    rid = _digits(region_id)
    return f"https://competitive.eva.gg/fr/circuit/{LL_CIRCUIT_ID}/competitions/region/{rid}" if rid else ""


def data_issues(league, model, with_maps=True, today=None):
    """Infos que la salle n'a pas mises à jour sur le site, en phrases courtes à envoyer au référent."""
    today = today or datetime.now().strftime("%Y-%m-%d")
    info, out = model["info"], []
    finished = (STATUS_FR["completed"], STATUS_FR["archived"])
    end = info.get("end_iso") or league.get("end") or ""
    if end and end < today and info.get("status") not in finished and not league_finished(league):
        out.append(f"la ligue est passée mais elle est encore « {info.get('status') or '?'} » sur le site "
                   "(pas « Terminé »)")
    if not model["teams"]:
        out.append("aucune équipe inscrite")
    no_score, no_maps = {}, {}
    for d in model["divisions"]:
        label = d["label"]
        played_matches = 0
        for r in d["rounds"]:
            for m in r["matches"]:
                a, b = m["sides"]
                if not (a.get("id") and b.get("id")):
                    continue
                forfeit = a.get("forfeit") or b.get("forfeit")
                scored = forfeit or (a.get("score") is not None and b.get("score") is not None)
                past = bool(m.get("day")) and m["day"] < today
                if m.get("status") == "completed":
                    played_matches += 1
                    if not scored:
                        no_score[label] = no_score.get(label, 0) + 1
                    elif with_maps and not forfeit and not m.get("maps"):
                        no_maps[label] = no_maps.get(label, 0) + 1
                elif past:
                    no_score[label] = no_score.get(label, 0) + 1
        rows = [r for r in d["standings"] if r.get("team_id")]
        has_matches = any(s.get("id") for r in d["rounds"] for m in r["matches"] for s in m["sides"])
        if not rows and has_matches:
            out.append(f"le classement de la {label} est vide")
        elif rows and played_matches and not any(r.get("played") for r in rows):
            out.append(f"le classement de la {label} n'est pas à jour (aucun match compté)")
    for label, n in no_score.items():
        out.append(f"{n} match{'s' if n > 1 else ''} sans score ({label})")
    for label, n in no_maps.items():
        out.append(f"{n} match{'s' if n > 1 else ''} sans le détail des maps ({label})")
    empty = [t["name"] for t in model["teams"] if not t["players"]]
    if empty:
        out.append(f"équipe{'s' if len(empty) > 1 else ''} sans joueurs inscrits : {', '.join(empty)}")
    return out


def de_ville(name):
    """« de Lille », « d'Amiens »."""
    return f"d'{name}" if name[:1].lower() in "aeiouyéèêâîôûh" else f"de {name}"


def discord_safe(text):
    """Texte venant du site, collé sur Discord : pas de mention (@everyone, @here, <@id>, <#salon>)
    ni de lien masqué [texte](lien). Un espace invisible casse ces syntaxes sans changer l'affichage."""
    s = clean(text).replace("@", "@\u200b")
    s = re.sub(r"<(?=[@#:]|a:)", "<\u200b", s)
    return s.replace("](", "]\u200b(")


def referent_message(city, month_label, issues, url="", referent=""):
    """Message à envoyer au référent de la salle (Discord…) pour qu'il complète le site."""
    issues = [discord_safe(i) for i in issues]
    name_de = de_ville(discord_safe(title_case(city)))
    lines = [f"Salut {referent}," if referent else "Salut,", "",
             f"Pour la page Liquipedia de la ligue locale {name_de} ({month_label}), "
             "il manque des infos sur le site EVA :"]
    lines += [f"- {i}" for i in issues]
    if url:
        lines += ["", f"Lien : {url}"]
    lines += ["", "Tu pourrais les mettre à jour quand tu as un moment ? Merci !"]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Équipes homonymes : même nom dans plusieurs villes -> « Nom (Ville) »
# ---------------------------------------------------------------------------

def team_lp_name(cfg, name, region=""):
    """Nom Liquipedia d'une équipe : d'abord le nom propre à la salle (homonymes, « equipes_par_ville »),
    puis la correspondance générale (« equipes »), sinon le nom du site."""
    per_city = lookup(cfg.get("equipes_par_ville"), region) if region else None
    if isinstance(per_city, dict):
        hit = lookup(per_city, name)
        if isinstance(hit, str) and hit.strip():
            return hit.strip()
    hit = lookup(cfg.get("equipes"), name)
    return hit.strip() if isinstance(hit, str) and hit.strip() else name


def team_is_mapped(cfg, name, region=""):
    return team_lp_name(cfg, name, region) != name or lookup(cfg.get("equipes"), name) is not None


def find_homonyms(rosters):
    """rosters : {salle: {nom d'équipe: joueurs}}. Retourne {nom en minuscules: [salles]} pour les noms
    portés par des équipes différentes dans plusieurs salles (moins de 2 joueurs en commun :
    une même équipe qui joue dans deux salles n'est pas un homonyme)."""
    by_name = {}
    for region, teams in rosters.items():
        for name, players in teams.items():
            by_name.setdefault(clean(name).lower(), []).append((region, {clean(p).lower() for p in players}))
    out = {}
    for key, entries in by_name.items():
        regions = sorted({r for r, _ in entries})
        if len(regions) < 2:
            continue
        if any(a[0] != b[0] and len(a[1] & b[1]) < 2 for i, a in enumerate(entries) for b in entries[i + 1:]):
            out[key] = regions
    return out


def short_name_suggestion(name):
    """Nom court proposé pour un modèle d'équipe (à vérifier) : initiales, ou 3 premières lettres."""
    words = re.findall(r"[^\W_]+", re.sub(r"\(.*?\)", "", name or ""))
    s = "".join(w[0] for w in words)[:4] if len(words) >= 2 else (words[0][:3] if words else "")
    return s.upper()


def lp_team_page_cities(names, cfg=None, progress=None):
    """{nom en minuscules: villes trouvées dans l'infobox de la page d'équipe Liquipedia (city, arena)}."""
    out = {}
    names = [n for n in dict.fromkeys(clean(n) for n in names) if n]
    for start in range(0, len(names), 50):
        chunk = names[start:start + 50]
        data = lp_request({"action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main",
                           "redirects": "1", "titles": "|".join(wk(n) for n in chunk)}, "query", cfg,
                          progress=progress)
        q = data.get("query") if isinstance(data, dict) and isinstance(data.get("query"), dict) else {}
        alias = {}
        for key in ("normalized", "redirects"):
            for item in q.get(key) or []:
                if isinstance(item, dict):
                    alias[clean(item.get("from")).lower()] = clean(item.get("to")).lower()
        found = {}
        for page in q.get("pages") or []:
            if not isinstance(page, dict) or page.get("missing"):
                continue
            revs = page.get("revisions") or [{}]
            text = str(((revs[0].get("slots") or {}).get("main") or {}).get("content") or "")
            cities = {clean(v).lower() for v in re.findall(r"\|\s*(?:city2?|arena2?)\s*=\s*([^\n|}]+)", text)}
            found[clean(page.get("title")).lower()] = {c for c in cities if c}
        for n in chunk:
            key = n.lower()
            for _ in range(3):  # titre normalisé puis redirection
                key = alias.get(key, key)
            out[n.lower()] = found.get(key, set())
    return out


def resolve_homonyms(results, cfg, check=None, page_cities=None, progress=None):
    """Équipes qui portent le même nom dans plusieurs villes du lot : chacune devient « Nom (Ville) ».
    Si le modèle « Nom » existe déjà et que sa page Liquipedia indique la ville, cette ville le garde.
    Retourne ({salle: {nom du site: nom Liquipedia}}, remarques)."""
    check = check or check_teams_on_liquipedia
    page_cities = page_cities or lp_team_page_cities
    rosters, display, names = {}, {}, {}
    for res in results:
        region = res["region"]
        display[region] = res["city_display"]
        for e in res["months"]:
            if not e.get("model"):
                continue
            for t in e["model"]["teams"]:
                if team_is_mapped(cfg, t["name"], region):
                    continue  # nom déjà choisi dans les réglages : on n'y touche pas
                rosters.setdefault(region, {}).setdefault(t["name"], set()).update(strip_player_tags(t["players"]))
                names.setdefault(clean(t["name"]).lower(), {})[region] = t["name"]
    homonyms = find_homonyms(rosters)
    if not homonyms:
        return {}, []
    notes, owners = [], {}
    plain = sorted({next(iter(names[k].values())) for k in homonyms}, key=str.lower)
    found = check(plain, cfg, progress)
    existing = [n for n in plain if found.get(n)]
    if existing:
        cities = page_cities([found[n] for n in existing], cfg, progress)
        for n in existing:
            seen = cities.get(clean(found[n]).lower(), set())
            match = [r for r in homonyms[n.lower()] if display[r].lower() in seen or r.lower() in seen]
            if len(match) == 1:
                owners[n.lower()] = match[0]
                notes.append(f"« {n} » : le modèle existant est celui {de_ville(display[match[0]])}, "
                             "les autres villes ont leur propre nom.")
            else:
                notes.append(f"Le modèle « {n} » existe déjà sur Liquipedia : vérifie à quelle ville il correspond.")
    mappings = {}
    for key, regions in homonyms.items():
        for region in regions:
            if owners.get(key) == region:
                continue
            site_name = names[key][region]
            mappings.setdefault(region, {})[site_name] = f"{clean(site_name)} ({display[region]})"
    return mappings, notes


def save_city_team_mappings(mappings, path=None):
    """Ajoute {salle: {nom du site: nom Liquipedia}} dans « equipes_par_ville » (le reste est gardé)."""
    with _config_lock:
        _save_city_team_mappings(mappings, path)


def _save_city_team_mappings(mappings, path=None):
    path = path or CONFIG_PATH
    try:
        data = read_json_file(path) if os.path.exists(path) else copy.deepcopy(DEFAULT_CONFIG)
    except (OSError, ValueError, RecursionError) as e:
        raise ConfigError(f"Le fichier {os.path.basename(path)} n'est pas valide : {e}")
    if not isinstance(data, dict):
        raise ConfigError(f"Le fichier {os.path.basename(path)} n'est pas valide.")
    by_city = data.get("equipes_par_ville") if isinstance(data.get("equipes_par_ville"), dict) else {}
    for region, teams in mappings.items():
        cur = by_city.get(region) if isinstance(by_city.get(region), dict) else {}
        for site_name, lp_name in teams.items():
            if clean(site_name) and clean(lp_name):
                cur[clean(site_name)[:200]] = clean(lp_name)[:200]
        by_city[clean(region)[:100]] = cur
    data["equipes_par_ville"] = by_city
    write_json_atomic(path, data)


def regenerate_city_pages(res, cfg):
    """Refait la page du mois et le classement d'une ville avec les noms d'équipes à jour."""
    res["page"], res["text"], res["notes"] = liquipedia_page(res["model"], cfg)
    res["rank_page"], res["rank_text"], res["rank_notes"] = ranking_page(res["months"], cfg, res["region_id"])
    names = {}
    for e in res["months"]:
        if e.get("model"):
            names.update(model_team_names(e["model"], cfg))
    res["teams"] = names
    return res


# ---------------------------------------------------------------------------
# Création des modèles d'équipe : le programme remplit le formulaire de Liquipedia,
# tu vérifies et tu cliques toi-même sur « Create templates »
# ---------------------------------------------------------------------------

TEAM_TEMPLATE_URL = "https://liquipedia.net/eva/Special:TeamTemplate?evall=1"
# Les valeurs du modèle sont passées après le « # » de l'adresse (jamais envoyé au serveur) : plus besoin
# d'autoriser Liquipedia à lire le presse-papiers (une autorisation que tout script de liquipedia.net,
# publicités comprises, pourrait ensuite utiliser pour lire ce que tu copies).
# Favori Chrome (« bookmarklet ») : sur Special:TeamTemplate, il lit ces valeurs et remplit Name, Template Name,
# Bracket Display Name et Short Name. Il ne clique jamais sur « Create ».
TEAM_TEMPLATE_JS = (
    "const m=location.hash.match(/^#evall=([A-Za-z0-9_-]{1,3000})$/);"
    "if(!m){%(nohash)s}"
    "let d;try{const b=atob(m[1].replace(/-/g,'+').replace(/_/g,'/'));"
    "d=JSON.parse(new TextDecoder().decode(Uint8Array.from(b,c=>c.charCodeAt(0))))}catch(e){%(bad)s}"
    "history.replaceState(null,'',location.pathname+location.search);"
    "const clean=v=>String(v||'').replace(/[<>\\[\\]{}|#\\u0000-\\u001f\\u007f]/g,'').slice(0,200);"
    "const f={wpCreateName:d.name,wpCreateTemplate:d.template,wpCreateBracketName:d.bracket,"
    "wpCreateShortName:d.short};let first=null;"
    "for(const[n,v]of Object.entries(f)){const i=document.querySelector('input[name=\"'+n+'\"]');"
    "if(!i)continue;i.value=clean(v);"
    "i.dispatchEvent(new Event('input',{bubbles:true}));i.dispatchEvent(new Event('change',{bubbles:true}));"
    "first=first||i}"
)
TEAM_TEMPLATE_BOOKMARKLET = (
    "javascript:(()=>{"
    "if(location.hostname!=='liquipedia.net'||!/^\\/eva\\/Special:TeamTemplate/.test(location.pathname)){"
    "alert(\"Ouvre d'abord la page Special:TeamTemplate de Liquipedia EVA.\");return}"
    + TEAM_TEMPLATE_JS % {
        "nohash": "alert(\"Clique d'abord sur Remplir sur Liquipedia dans EVA Ligue Locale.\");return",
        "bad": "alert(\"Donnees illisibles.\");return"}
    + "if(first){first.scrollIntoView({block:'center'});first.focus()}"
    "else alert(\"Formulaire introuvable sur cette page.\")})();"
)


def template_values(name):
    """Valeurs du formulaire pour un nom de modèle ; « Up (Amiens) » s'affiche « Up » dans les arbres."""
    name = clean(name)
    m = re.fullmatch(r"(.+?) \((.+)\)", name)
    return {"name": name, "template": name.lower(), "bracket": m.group(1) if m else "",
            "short": short_name_suggestion(m.group(1) if m else name)}


def team_template_payload(t):
    """Valeurs du formulaire (JSON) encodées pour l'adresse : base64 sans « = »."""
    data = json.dumps({k: clean(t.get(k))[:200] for k in ("name", "template", "bracket", "short")}, ensure_ascii=False)
    return base64.urlsafe_b64encode(data.encode("utf-8")).decode("ascii").rstrip("=")


def team_template_url(t):
    """Special:TeamTemplate avec les valeurs du modèle après le « # » (lues par le script Chrome ou le favori)."""
    return f"{TEAM_TEMPLATE_URL}#evall={team_template_payload(t)}"


def templates_to_create(missing, results, mappings):
    """Valeurs à mettre dans Special:TeamTemplate pour chaque équipe sans modèle."""
    origin = {}
    for region, teams in mappings.items():
        for site_name, lp_name in teams.items():
            origin[lp_name] = site_name
    city_of = {}
    for res in results:
        for lp_name in res["teams"].values():
            city_of.setdefault(lp_name, res["city_display"])
    out = []
    for name in sorted(missing, key=str.lower):
        base = origin.get(name, "") or template_values(name)["bracket"]
        out.append({"name": name, "template": name.lower(), "bracket": base,
                    "short": short_name_suggestion(base or name), "city": city_of.get(name, "")})
    return out


# ---------------------------------------------------------------------------
# Sécurité : liens, programmes externes, noms de fichiers
# ---------------------------------------------------------------------------

SAFE_URL_SCHEMES = ("http", "https")
WINDOWS_RESERVED = ({"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {f"COM{i}" for i in "123456789¹²³"}
                    | {f"LPT{i}" for i in "123456789¹²³"})


def is_safe_url(url):
    """Seuls les liens web (http/https) vers un vrai site sont ouverts.
    Un lien file:, javascript:, ms-…: ou autre protocole Windows pourrait lancer un programme."""
    try:
        parts = urllib.parse.urlsplit(str(url).strip())
    except ValueError:
        return False
    return (parts.scheme.lower() in SAFE_URL_SCHEMES and bool(parts.hostname)
            and not any(c in str(url) for c in "\r\n\t\x00"))


TRUSTED_HOSTS = {"competitive.eva.gg", "play.toornament.com", "liquipedia.net"}


def url_host(url):
    """Nom du site d'un lien, en lettres simples (un « ẹva.gg » piégé s'affiche xn--…)."""
    try:
        host = urllib.parse.urlsplit(str(url).strip()).hostname or ""
        return host.encode("idna").decode("ascii")
    except (UnicodeError, ValueError):
        return "?"


def open_url(url):
    if is_safe_url(url):
        host = url_host(url)
        if host not in TRUSTED_HOSTS and not messagebox.askyesno(
                "Lien externe", f"Ce lien vient du site EVA et mène vers un autre site :\n\n{host}\n\n"
                                f"{str(url).strip()[:300]}\n\nL'ouvrir ?"):
            return
        webbrowser.open(str(url).strip())
    else:
        messagebox.showwarning("Lien bloqué", "Ce lien n'a pas été ouvert car ce n'est pas un lien web "
                               f"(http/https) :\n{str(url)[:200]}")


def windows_notepad():
    """Chemin complet du Bloc-notes, ou None. Jamais « notepad.exe » tout court : Windows irait chercher
    d'abord dans le dossier courant, où un faux notepad.exe pourrait traîner."""
    path = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", "notepad.exe")
    return path if os.path.isfile(path) else None


def open_text_file(path):
    """Ouvre un fichier texte dans l'éditeur (OSError si impossible)."""
    if sys.platform.startswith("win"):
        notepad = windows_notepad()
        if notepad:
            subprocess.Popen([notepad, path])
        else:
            os.startfile(path)  # éditeur associé par Windows
    elif sys.platform == "darwin":
        subprocess.Popen(["/usr/bin/open", "-t", path])
    else:
        subprocess.Popen(["xdg-open", path])


def safe_filename(name):
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]+', "_", BIDI_RE.sub("", str(name))).strip(" ._")
    if s.split(".")[0].strip(" ").upper() in WINDOWS_RESERVED:
        s = "_" + s
    return s[:100] or "tournoi"


# ---------------------------------------------------------------------------
# Liquipedia : équipes sans modèle (TeamOpponent afficherait une erreur)
# ---------------------------------------------------------------------------

LP_API = "https://liquipedia.net/eva/api.php"
LP_WAIT = {"parse": 31.0, "opensearch": 2.1, "query": 2.1}  # règles de l'API Liquipedia : parse 1/30 s, le reste 1/2 s
TEAM_CACHE_PATH = os.path.join(DATA_DIR, "liquipedia_equipes.json")
TEAM_CACHE_DAYS = {True: 7, False: 1}  # équipe connue : 7 jours ; inconnue : revérifiée chaque jour
_lp_lock = threading.Lock()
_lp_last = {}


class LiquipediaError(Exception):
    pass


def lp_user_agent(cfg=None):
    """Liquipedia demande un User-Agent qui nomme l'outil (et idéalement un contact, réglage « contact_liquipedia »)."""
    ua = "EVA-Ligue-Locale/" + APP_VERSION + " (+https://github.com/enferno78/eva-ligue-locale; Liquipedia EVA editor tool)"
    contact = re.sub(r"[^\w@.\-+: /]", "", str((cfg or {}).get("contact_liquipedia") or ""))[:80].strip()
    return f"{ua[:-1]}; contact: {contact})" if contact else ua


def _lp_wait(kind, progress=None):
    """Respecte l'intervalle minimum entre deux requêtes du même type."""
    with _lp_lock:
        wait = _lp_last.get(kind, 0) + LP_WAIT.get(kind, 2.1) - time.monotonic()
        if wait > 0:
            if progress:
                progress(f"Liquipedia : attente de {int(wait) + 1} s (règles de l'API)…")
            time.sleep(wait)
        _lp_last[kind] = time.monotonic()


def gunzip_limited(body, limit=MAX_RESPONSE_BYTES):
    """Décompresse une réponse gzip sans jamais dépasser limit octets en mémoire."""
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = d.decompress(body, limit + 1)
    if len(out) > limit or d.unconsumed_tail:
        raise LiquipediaError("Réponse de Liquipedia trop grosse : requête annulée.")
    if not d.eof:
        raise ValueError("gzip incomplet")
    return out


def lp_request(params, kind, cfg=None, post=False, progress=None):
    _lp_wait(kind, progress)
    data = urllib.parse.urlencode(dict(params, format="json", formatversion="2")).encode("utf-8")
    url = LP_API if post else f"{LP_API}?{data.decode('ascii')}"
    req = urllib.request.Request(url, data=data if post else None, headers={
        "User-Agent": lp_user_agent(cfg), "Accept": "application/json", "Accept-Encoding": "gzip"})
    try:
        with _OPENER.open(req, timeout=TIMEOUT) as resp:
            if not resp.geturl().startswith(LP_API):
                raise LiquipediaError("Redirection inattendue de Liquipedia : requête annulée.")
            body = read_limited(resp, MAX_RESPONSE_BYTES)
            if len(body) > MAX_RESPONSE_BYTES:
                raise LiquipediaError("Réponse de Liquipedia trop grosse : requête annulée.")
            if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                body = gunzip_limited(body)
            if len(body) > MAX_RESPONSE_BYTES:
                raise LiquipediaError("Réponse de Liquipedia trop grosse : requête annulée.")
            out = json_strict(body.decode("utf-8"))
    except ApiError as e:
        raise LiquipediaError(str(e))
    except urllib.error.HTTPError as e:
        raise LiquipediaError(f"Erreur HTTP {e.code} de Liquipedia" + (" (trop de requêtes : réessaie plus tard)" if e.code == 429 else ""))
    except (urllib.error.URLError, OSError) as e:
        raise LiquipediaError(f"Liquipedia ne répond pas ({getattr(e, 'reason', e)})")
    except (ValueError, RecursionError, EOFError, zlib.error):
        raise LiquipediaError("Réponse illisible de Liquipedia.")
    if isinstance(out, dict) and out.get("error"):
        raise LiquipediaError(f"Liquipedia: {clean((out['error'] or {}).get('info'))[:200]}")
    return out


def load_team_cache():
    try:
        data = read_json_file(TEAM_CACHE_PATH)
    except (OSError, ValueError, RecursionError):
        return {}
    cache, now = {}, time.time()
    if isinstance(data, dict):
        for key, v in data.items():
            if isinstance(key, str) and isinstance(v, dict) and isinstance(v.get("ok"), bool):
                age_days = (now - (_num(v.get("t")) or 0)) / 86400
                if 0 <= age_days <= TEAM_CACHE_DAYS[v["ok"]]:
                    cache[key[:200]] = {"ok": v["ok"], "name": clean(v.get("name"))[:200], "t": v.get("t")}
    return cache


def check_teams_on_liquipedia(names, cfg=None, progress=None, use_cache=True):
    """{nom: nom Liquipedia exact, ou None si l'équipe n'a pas de modèle}.
    Une seule requête « parse » pour toutes les équipes (résultat gardé en cache)."""
    names = [n for n in dict.fromkeys(clean(n) for n in names) if n]
    cache = load_team_cache() if use_cache else {}
    result, todo, fresh = {}, [], {}
    for n in names:
        hit = cache.get(n.lower())
        if hit:
            result[n] = hit["name"] if hit["ok"] else None
        else:
            todo.append(n)
    for start in range(0, len(todo), 50):
        chunk = todo[start:start + 50]
        # repères texte autour de chaque équipe pour retrouver sa partie dans le HTML rendu
        text = " ".join(f"LPTEAMSTART{i}X {{{{TeamShort|{wk(n)}}}}} LPTEAMEND{i}X" for i, n in enumerate(chunk))
        if progress:
            progress(f"Vérification de {len(chunk)} équipe(s) sur Liquipedia…")
        out = lp_request({"action": "parse", "contentmodel": "wikitext", "prop": "text",
                          "disablelimitreport": "1", "text": text}, "parse", cfg, post=True, progress=progress)
        parsed = out.get("parse") if isinstance(out, dict) and isinstance(out.get("parse"), dict) else {}
        html_text = str(parsed.get("text") or "")
        for i, n in enumerate(chunk):
            m = re.search(rf"LPTEAMSTART{i}X(.*?)LPTEAMEND{i}X", html_text, re.S)
            part = m.group(1) if m else ""
            hl = re.search(r'data-highlighting-class="([^"]{1,200})"', part)
            if hl and "class=\"error\"" not in part:
                result[n] = clean(html.unescape(hl.group(1)))
            else:
                result[n] = None
            fresh[n.lower()] = {"ok": result[n] is not None, "name": result[n] or "", "t": time.time()}
    if fresh:
        with _config_lock:
            merged = load_team_cache()
            merged.update(fresh)
            try:
                write_json_atomic(TEAM_CACHE_PATH, merged)
            except OSError:
                pass
    return result


def known_team_names(page_prefix, cfg=None, progress=None):
    """Noms d'équipes déjà utilisés sur les pages Liquipedia de la même ville
    (ex. toutes les pages « League Local/2026/Amiens/… ») : ce sont des modèles qui existent."""
    prefix = page_prefix.replace("_", " ").strip("/ ") + "/"
    if progress:
        progress("Lecture des autres pages Liquipedia de cette ville…")
    out = lp_request({"action": "query", "list": "allpages", "apnamespace": "0", "apprefix": prefix,
                      "aplimit": "50"}, "query", cfg, progress=progress)
    query = out.get("query") if isinstance(out, dict) and isinstance(out.get("query"), dict) else {}
    titles = [p["title"] for p in (query.get("allpages") or [])
              if isinstance(p, dict) and isinstance(p.get("title"), str) and "|" not in p["title"]]
    if not titles:
        return []
    out = lp_request({"action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main",
                      "titles": "|".join(titles[:20])}, "query", cfg, progress=progress)
    query = out.get("query") if isinstance(out, dict) and isinstance(out.get("query"), dict) else {}
    names, seen = [], set()
    for page in query.get("pages") or []:
        revs = page.get("revisions") if isinstance(page, dict) else None
        rev = revs[0] if isinstance(revs, list) and revs and isinstance(revs[0], dict) else {}
        content = (((rev.get("slots") or {}).get("main") or {}).get("content")) or ""
        for m in re.finditer(r"\{\{(?:Team)?Opponent\|([^|}\n]{1,100})|\|team\d+=([^|}\n]{1,100})", str(content)):
            n = clean(m.group(1) or m.group(2))
            if n and n.upper() != "TBD" and n.lower() not in seen:
                seen.add(n.lower())
                names.append(n)
    return names


def suggest_liquipedia_teams(name, cfg=None, progress=None, candidates=None):
    """Noms Liquipedia proches : d'abord parmi les équipes des autres pages de la ville,
    sinon recherche Liquipedia sur le 1er mot du nom."""
    low = name.lower()
    words = [w for w in re.findall(r"[\w'.&-]+", name) if len(w) > 1]
    first = words[0].lower() if words else ""
    scored = []
    for c in candidates or []:
        score = difflib.SequenceMatcher(None, low, c.lower()).ratio()
        if first and c.lower().startswith(first):
            score += 0.25
        if score >= 0.55:
            scored.append((score, c))
    if scored:
        return [c for _, c in sorted(scored, key=lambda x: -x[0])[:3]]
    if not words:
        return []
    out = lp_request({"action": "opensearch", "search": words[0], "limit": "10", "namespace": "0"},
                     "opensearch", cfg, progress=progress)
    titles = [clean(t) for t in (out[1] if isinstance(out, list) and len(out) > 1 and isinstance(out[1], list) else [])
              if isinstance(t, str)]
    ranked = sorted(((difflib.SequenceMatcher(None, low, t.lower()).ratio(), t) for t in titles), key=lambda x: -x[0])
    return [t for score, t in ranked if score >= 0.45][:3]


def save_team_mappings(mappings, path=None):
    """Ajoute {nom du site: nom Liquipedia} dans « equipes » du fichier de réglages (le reste est gardé)."""
    with _config_lock:
        _save_team_mappings(mappings, path)


def _save_team_mappings(mappings, path=None):
    path = path or CONFIG_PATH
    try:
        data = read_json_file(path) if os.path.exists(path) else copy.deepcopy(DEFAULT_CONFIG)
    except (OSError, ValueError, RecursionError) as e:
        raise ConfigError(f"Le fichier {os.path.basename(path)} n'est pas valide : {e}")
    if not isinstance(data, dict):
        raise ConfigError(f"Le fichier {os.path.basename(path)} n'est pas valide.")
    teams = data.get("equipes") if isinstance(data.get("equipes"), dict) else {}
    for site_name, lp_name in mappings.items():
        if clean(site_name) and clean(lp_name):
            teams[clean(site_name)[:200]] = clean(lp_name)[:200]
    data["equipes"] = teams
    write_json_atomic(path, data)


# ---------------------------------------------------------------------------
# Aide à la notabilité : participations et places des joueurs d'une ville sur une saison
# ---------------------------------------------------------------------------

LP_TIER_NAMES = {"1": "S-Tier", "2": "A-Tier", "3": "B-Tier", "4": "C-Tier", "5": "D-Tier"}


def league_page_title(league_name, region, cfg):
    """Titre de la page Liquipedia d'une ligue locale (ex. « Amiens League - October »),
    calculé comme dans la page générée."""
    city = lookup(cfg.get("villes"), region) or title_case(region) or "City"
    series_short = lookup(cfg.get("series"), region) or lookup(cfg.get("series"), city) or city
    month_n = month_from_name(league_name)
    month = MONTHS_EN[month_n - 1] if month_n else clean(league_name)
    return f"{clean(series_short)} League - {month}"


def calculator_tier(cfg):
    """Colonne Tier comme sur Liquipedia, ex. « D-Tier (Monthly) » : le calculateur y lit la lettre et le type."""
    tier = LP_TIER_NAMES.get(str(cfg.get("liquipediatier", "5")).strip(), "D-Tier")
    kind = clean(cfg.get("liquipediatiertype"))
    return f"{tier} ({kind})" if kind else tier


def season_players(city_id, leagues, cfg, progress=None, source=DEFAULT_SOURCE):
    """Résultats de chaque joueur sur les ligues données (une ville, une saison)."""
    players = {}
    points_cfg = cfg.get("points") if isinstance(cfg.get("points"), dict) else {}
    for n, lg in enumerate(leagues, 1):
        if progress:
            progress(f"Notabilité : {lg['name']} ({n}/{len(leagues)})…")
        tid = safe_id(lg["id"])
        participants = api_get_all("/participants", {"tournament_ids": tid}, source)
        groups = api_get_all("/groups", {"tournament_ids": tid}, source)
        stages = api_get_all("/stages", {"tournament_ids": tid}, source)
        ranking = []
        for st in stages[:MAX_STAGES]:
            try:
                ranking += api_get_all("/ranking-items", {"stage_ids": safe_id(st.get("id"))}, source)
            except ApiError:
                pass
        group_label = {_id(g): division_name(g.get("name") or f"Division {g.get('number', '?')}") for g in groups}
        place = {}  # équipe -> (division, place)
        for it in ranking:
            p = it.get("participant") if isinstance(it.get("participant"), dict) else {}
            gid = _id((it.get("ranking") or {}).get("group")) if isinstance(it.get("ranking"), dict) else None
            pos = _num(it.get("position"))
            if p.get("id") and pos:
                place[p["id"]] = (group_label.get(gid, "Division"), int(pos))
        month_n = month_from_name(lg["name"])
        month = MONTHS_EN[month_n - 1] if month_n else lg["name"]
        for team in participants:
            lineup = [l for l in (team.get("lineup") or []) if isinstance(l, dict) and clean(l.get("name"))]
            names = [clean(l.get("name")) for l in lineup]
            shorts = strip_player_tags(names)
            div, pos = place.get(team.get("id"), (None, None))
            div_num = division_number(div, 0) if div else None
            pts_list = points_cfg.get(str(div_num)) if div_num else None
            pts = _num(pts_list[pos - 1]) if isinstance(pts_list, list) and pos and pos <= len(pts_list) else None
            for l, raw_name, short in zip(lineup, names, shorts):
                user_id = _digits(_id(l.get("playerUser")) if isinstance(l.get("playerUser"), dict) else None)
                key = f"id:{user_id}" if user_id else f"nom:{short.lower()}"
                pl = players.setdefault(key, {"player": short, "teams": [], "results": []})
                team_name = clean(team.get("name"))
                if team_name and team_name not in pl["teams"]:
                    pl["teams"].append(team_name)
                pl["results"].append({"league": lg["name"], "month": month, "division": div, "div_num": div_num,
                                      "place": pos, "points": pts,
                                      "date": _iso_date(lg.get("end")) or _iso_date(lg.get("start")),
                                      "title": league_page_title(lg["name"], lg.get("region") or "", cfg)})
    rows = []
    for pl in players.values():
        res = pl["results"]
        ranked = [r for r in res if r["div_num"] and r["place"]]
        best = min(ranked, key=lambda r: (r["div_num"], r["place"])) if ranked else None
        rows.append({
            "player": pl["player"],
            "teams": ", ".join(pl["teams"]),
            "leagues": len(res),
            "best_division": best["division"] if best else "",
            "best_place": best["place"] if best else None,
            "wins": sum(1 for r in ranked if r["place"] == 1),
            "points": sum(r["points"] or 0 for r in res),
            "calc": [{"date": r["date"], "place": ordinal_en(r["place"]), "tier": calculator_tier(cfg),
                      "tournament": r["title"]} for r in res if r["place"] and r["date"]],
            "detail": " ; ".join(
                f"{r['month']} : {r['division'] or '?'} {ordinal_fr(r['place']) if r['place'] else '-'}"
                + (f" ({fmt_num(r['points'])} pts)" if r["points"] is not None else "") for r in res),
        })
    rows.sort(key=lambda r: (-r["points"], -r["leagues"], r["player"].lower()))
    return rows


def csv_cell(value):
    """Cellule CSV sans danger : une valeur qui commence par = + - @ ne devient pas une formule Excel."""
    s = "" if value is None else str(value)
    s = re.sub(r"[\x00-\x08\x0b-\x1f]", " ", s)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r", "＝", "＋", "－", "＠") else s


NOTABILITY_COLUMNS = [("player", "Joueur"), ("teams", "Équipe(s)"), ("leagues", "Ligues jouées"),
                      ("best_division", "Meilleure division"), ("best_place", "Meilleure place"),
                      ("wins", "1res places"), ("points", "Points LL"), ("detail", "Détail")]


def calculator_text(row):
    """Résultats d'un joueur au format du calculateur NotabiliteEVA :
    « EVA_NOTA<tab>joueur » puis une ligne par tournoi : date, place, tier, tournoi (séparés par des tabulations)."""
    def cell(x):
        return re.sub(r"[\t\r\n\x00-\x1f]+", " ", str(x or "")).strip()
    lines = [f"EVA_NOTA\t{cell(row['player'])}"]
    for r in sorted(row.get("calc") or [], key=lambda r: r["date"], reverse=True):
        lines.append("\t".join(cell(r[k]) for k in ("date", "place", "tier", "tournament")))
    return "\n".join(lines)


def notability_csv(rows, delimiter=";"):
    """Tableau de notabilité en CSV (« ; » pour Excel) ou en texte à tabulations (copier-coller)."""
    out = io.StringIO()
    writer = csv.writer(out, delimiter=delimiter, lineterminator="\r\n")
    writer.writerow([label for _, label in NOTABILITY_COLUMNS])
    for r in rows:
        writer.writerow([csv_cell(r[key]) for key, _ in NOTABILITY_COLUMNS])
    return out.getvalue()


def split_sections(text):
    """Découpe le wikitext en sections : en-tête (onglets + infobox) puis chaque « ==Titre== »."""
    parts, current, title = [], [], "En-tête (onglets + infobox)"
    for line in (text or "").split("\n"):
        m = re.match(r"^==([^=].*?)==\s*$", line)
        if m:
            if any(x.strip() for x in current):
                parts.append((title, "\n".join(current).strip("\n") + "\n"))
            title, current = m.group(1).strip(), [line]
        else:
            current.append(line)
    if any(x.strip() for x in current):
        parts.append((title, "\n".join(current).strip("\n") + "\n"))
    return parts


# ---------------------------------------------------------------------------
# Pages déjà publiées : nouvelle, à jour ou à mettre à jour (lecture seule sur Liquipedia)
# ---------------------------------------------------------------------------

PUB_NEW, PUB_SAME, PUB_DIFF = "à créer", "à jour", "à mettre à jour"


def lp_page_contents(titles, cfg=None, progress=None):
    """{titre demandé: wikitext actuel sur Liquipedia, ou None si la page n'existe pas}.
    50 pages par requête, avec le rythme demandé par Liquipedia (1 requête / 2 s)."""
    out = {}
    titles = [t for t in dict.fromkeys(clean(t) for t in titles) if t]
    for start in range(0, len(titles), 50):
        chunk = titles[start:start + 50]
        if progress:
            progress(f"Comparaison avec Liquipedia ({start + len(chunk)}/{len(titles)})…")
        data = lp_request({"action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main",
                           "titles": "|".join(chunk)}, "query", cfg, progress=progress)
        q = data.get("query") if isinstance(data, dict) and isinstance(data.get("query"), dict) else {}
        alias = {clean(i.get("from")).lower(): clean(i.get("to")).lower()
                 for i in q.get("normalized") or [] if isinstance(i, dict)}
        found = {}
        for page in q.get("pages") or []:
            if not isinstance(page, dict):
                continue
            title = clean(page.get("title")).lower()
            if page.get("missing") or page.get("invalid"):
                found[title] = None
                continue
            revs = page.get("revisions") or [{}]
            found[title] = str(((revs[0].get("slots") or {}).get("main") or {}).get("content") or "")
        for t in chunk:
            out[t] = found.get(alias.get(t.lower(), t.lower()))
    return out


def _norm_wikitext(text):
    lines = [line.rstrip() for line in str(text or "").replace("\r\n", "\n").split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def publish_status(current, generated):
    """Page sur Liquipedia comparée à la page préparée (espaces en fin de ligne et lignes vides ignorés)."""
    if current is None:
        return PUB_NEW
    return PUB_SAME if _norm_wikitext(current) == _norm_wikitext(generated) else PUB_DIFF


MAX_DIFF_LINES = 4000  # une page de ligue fait ~300 lignes ; au-delà, difflib peut geler la fenêtre


def wikitext_diff(current, generated, max_lines=600):
    """Différences lisibles : « - » ce qui est sur Liquipedia, « + » ce que le programme a préparé."""
    def lines_of(text):
        return [line[:1000] for line in _norm_wikitext(text).split("\n")[:MAX_DIFF_LINES]]
    a, b = lines_of(current), lines_of(generated)
    lines = list(difflib.unified_diff(a, b, "Liquipedia", "EVA Ligue Locale", lineterm="", n=1))
    if _norm_wikitext(current).count("\n") >= MAX_DIFF_LINES:
        lines.insert(0, f"(page Liquipedia très longue : seules les {MAX_DIFF_LINES} premières lignes sont comparées)")
    if len(lines) > max_lines:
        lines = lines[:max_lines] + [f"… ({len(lines) - max_lines} lignes de plus)"]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Automatisation : préparation du mois, revérification des salles en retard
# ---------------------------------------------------------------------------

AUTO_RECHECK_HOURS = 20      # salles en retard : revérifiées au plus une fois par jour
AUTO_GRACE_DAYS = 2          # un mois est préparé au plus tard 2 jours après sa fin


def month_label(key):
    """(2026, 11) -> « 2026-11 »."""
    return f"{key[0]}-{key[1]:02d}"


def month_title(key):
    """(2026, 11) -> « November 2026 »."""
    return f"{MONTHS_EN[key[1] - 1]} {key[0]}"


def month_title_fr(key):
    """(2026, 11) -> « novembre 2026 »."""
    return f"{MONTHS_FR_NAMES[key[1] - 1]} {key[0]}"


def clean_month_summaries(data):
    """Résumé des mois préparés (statut de chaque ville, sans les pages), nettoyé ; 6 mois au plus."""
    out = {}
    src = data.get("mois") if isinstance(data.get("mois"), dict) else {}
    for label in sorted(k for k in src if isinstance(k, str) and re.fullmatch(r"\d{4}-\d{2}", k))[-6:]:
        rows = src[label] if isinstance(src[label], dict) else {}
        cleaned = {}
        for iid, r in list(rows.items())[:300]:
            if not (isinstance(iid, str) and re.fullmatch(r"(?:ville-)?\d{1,25}", iid) and isinstance(r, dict)):
                continue

            def txt(key, n=200):
                return clean(r.get(key))[:n] if isinstance(r.get(key), str) else ""

            missing = r.get("missing")
            cleaned[iid] = {
                "ville": txt("ville", 100), "page": txt("page"), "rank_page": txt("rank_page"),
                "pub_page": txt("pub_page") if txt("pub_page") in (PUB_NEW, PUB_SAME, PUB_DIFF) else "",
                "pub_rank": txt("pub_rank") if txt("pub_rank") in (PUB_NEW, PUB_SAME, PUB_DIFF) else "",
                "missing": ([clean(m)[:200] for m in missing if isinstance(m, str)][:100]
                            if isinstance(missing, list) else None),
                "issues": [clean(i)[:300] for i in (r.get("issues") or []) if isinstance(i, str)][:30],
                "short": txt("short", 60), "status": txt("status", 200),
                "url": txt("url") if is_safe_url(txt("url")) else ""}
        out[label] = cleaned
    return out


def auto_month_to_prepare(cities, prepared, today=None):
    """Mois à préparer tout seul : le plus récent dont toutes les ligues sont terminées sur le site,
    ou fini depuis AUTO_GRACE_DAYS jours (une salle oublie parfois de mettre « Terminé »).
    Seulement le mois en cours ou le précédent, jamais deux fois le même, jamais plus ancien que le dernier préparé."""
    today = today or datetime.now().date()
    by_month = {}
    for city in cities:
        seen = set()
        for lg in city.get("leagues") or []:  # du plus récent au plus ancien : une ligue par ville et par mois
            key = (league_year(lg), league_month(lg))
            if key[0] and key[1] and key not in seen:
                seen.add(key)
                by_month.setdefault(key, []).append(lg)
    done = {p for p in prepared if isinstance(p, str)}
    latest_done = max(done) if done else ""
    previous = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    for key in sorted(by_month, reverse=True):
        y, n = key
        if (y, n) > (today.year, today.month):
            continue  # mois à venir
        if (y, n) < previous:
            break  # seulement le mois en cours ou le précédent : jamais un vieux mois
        last_day = datetime(y, n, calendar.monthrange(y, n)[1]).date()
        month_over = (today - last_day).days >= AUTO_GRACE_DAYS
        all_finished = all(league_finished(lg) for lg in by_month[key])
        if all_finished or month_over:
            label = month_label(key)
            return key if label not in done and label > latest_done else None
    return None


def auto_state(state):
    """Partie « auto » du fichier de suivi, nettoyée."""
    auto = state.get("auto") if isinstance(state.get("auto"), dict) else {}
    prepared = [p for p in auto.get("prepared") or [] if isinstance(p, str) and re.fullmatch(r"\d{4}-\d{2}", p)]
    incomplete = {}
    if isinstance(auto.get("incomplete"), dict):
        for label, names in auto["incomplete"].items():
            if isinstance(label, str) and re.fullmatch(r"\d{4}-\d{2}", label) and isinstance(names, list):
                incomplete[label] = [clean(n)[:100] for n in names if isinstance(n, str)][:200]
    last = auto.get("last_recheck")
    return {"prepared": prepared[-24:], "incomplete": dict(list(incomplete.items())[-3:]),
            "last_recheck": float(last) if isinstance(last, (int, float)) and not isinstance(last, bool) else 0.0}


def save_settings(updates, path=None, replace_keys=()):
    """Enregistre plusieurs réglages d'un coup (fenêtre des réglages, assistant) ; le reste du fichier est gardé.
    replace_keys : réglages remplacés en entier (les autres sont simplement écrasés aussi, valeur par valeur)."""
    path = path or CONFIG_PATH
    with _config_lock:
        try:
            data = read_json_file(path) if os.path.exists(path) else copy.deepcopy(DEFAULT_CONFIG)
        except (OSError, ValueError, RecursionError) as e:
            raise ConfigError(f"Le fichier {os.path.basename(path)} n'est pas valide : {e}")
        if not isinstance(data, dict):
            raise ConfigError(f"Le fichier {os.path.basename(path)} n'est pas valide.")
        for key, value in updates.items():
            data[key] = value
        write_json_atomic(path, data)


def save_setting(key, value, path=None):
    """Change un seul réglage dans liquipedia_config.json (le reste est gardé)."""
    path = path or CONFIG_PATH
    with _config_lock:
        try:
            data = read_json_file(path) if os.path.exists(path) else copy.deepcopy(DEFAULT_CONFIG)
        except (OSError, ValueError, RecursionError) as e:
            raise ConfigError(f"Le fichier {os.path.basename(path)} n'est pas valide : {e}")
        if not isinstance(data, dict):
            raise ConfigError(f"Le fichier {os.path.basename(path)} n'est pas valide.")
        data[key] = value
        write_json_atomic(path, data)


def flash_window(widget):
    """Fait clignoter le programme dans la barre des tâches (Windows) pour attirer l'attention."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        class FLASHWINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.DWORD),
                        ("uCount", wintypes.UINT), ("dwTimeout", wintypes.DWORD)]

        hwnd = ctypes.windll.user32.GetParent(widget.winfo_id()) or widget.winfo_id()
        info = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, 0x3 | 0xC, 0, 0)  # tout, jusqu'au retour au premier plan
        ctypes.windll.user32.FlashWindowEx(ctypes.byref(info))
    except Exception:
        pass


def save_pages_to_folder(results, folder):
    """Enregistre la page du mois et le classement de chaque ville dans un dossier. Retourne le nombre."""
    os.makedirs(folder, exist_ok=True)
    n = 0
    for res in results:
        for page, text in ((res["page"], res["text"]), (res["rank_page"], res["rank_text"])):
            with open(os.path.join(folder, safe_filename(page) + ".txt"), "w", encoding="utf-8") as f:
                f.write(text)
            n += 1
    return n


# Script Chrome (extension Tampermonkey) : sur une page ouverte par le programme (?evall=1), il colle le code
# copié par le programme. Page d'édition : code collé puis aperçu ; Special:TeamTemplate : formulaire rempli.
# Il ne clique jamais sur « Save » ni sur « Create templates ».
USERSCRIPT_RAW = r"""// ==UserScript==
// @name         EVA Ligue Locale - remplissage automatique
// @namespace    eva-ligue-locale
// @version      1.2
// @description  Colle le code prepare par EVA Ligue Locale sur Liquipedia EVA. Ne publie jamais rien.
// @match        https://liquipedia.net/eva/*
// @run-at       document-idle
// @grant        none
// ==/UserScript==
(function () {
  'use strict';
  const params = new URLSearchParams(location.search);
  if (params.get('evall') !== '1') return;            // seulement les pages ouvertes par le programme
  const isEdit = params.get('action') === 'edit';
  const isTemplate = /^\/eva\/Special:TeamTemplate/.test(location.pathname);
  if (!isEdit && !isTemplate) return;
  // un lien venu d'ailleurs ne doit pas pouvoir faire coller le presse-papiers dans n'importe quelle page
  const title = (params.get('title') || '').replace(/ /g, '_');
  if (isEdit && !/^(League_Local\/|User:)/.test(title)) return;
  const MAX = 400000;

  function banner(text, withButton) {
    let box = document.getElementById('evall-banner');
    if (!box) {
      box = document.createElement('div');
      box.id = 'evall-banner';
      box.style.cssText = 'position:fixed;bottom:16px;right:16px;z-index:99999;background:#1f6feb;color:#fff;' +
        'padding:10px 14px;border-radius:6px;font:14px sans-serif;box-shadow:0 2px 8px rgba(0,0,0,.4);max-width:380px';
      document.body.appendChild(box);
    }
    box.textContent = text;
    if (withButton) {
      const b = document.createElement('button');
      b.textContent = 'Coller le code EVA';
      b.style.cssText = 'margin-left:10px;padding:4px 8px;cursor:pointer';
      b.addEventListener('click', () => run(true));
      box.appendChild(b);
    }
  }

  function setField(name, value) {
    const i = document.querySelector('input[name="' + name + '"]');
    if (!i) return;
    i.value = String(value || '').slice(0, 200);
    i.dispatchEvent(new Event('input', { bubbles: true }));
    i.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function fillTemplate() {
    %s
    if (first) first.scrollIntoView({ block: 'center' });
    banner('Formulaire rempli : verifie, puis clique toi-meme sur "Create templates".');
  }

  async function run(fromClick) {
    if (isTemplate) { fillTemplate(); return; }       // modele d'equipe : valeurs dans l'adresse, pas de presse-papiers
    let t;
    try { t = await navigator.clipboard.readText(); } catch (e) {
      banner('Autorise Liquipedia a lire le presse-papiers, ou clique ici :', true);
      return;
    }
    if (!t || t.length > MAX) { banner('Rien a coller : copie d\'abord le code depuis EVA Ligue Locale.'); return; }
    if (!t.startsWith('{{DISPLAYTITLE:')) { banner('Pas de page EVA dans le presse-papiers.'); return; }
    const box = document.getElementById('wpTextbox1');
    if (!box) return;
    const $ = window.jQuery;
    const ts = $ && $.fn && $.fn.textSelection;
    const current = ts ? $(box).textSelection('getContents') : box.value;
    if (current.trim() && !fromClick) {
      banner('Cette page existe deja : rien n\'a ete remplace. Le code EVA est dans le presse-papiers.', true);
      return;
    }
    if (ts) $(box).textSelection('setContents', t); else box.value = t;
    banner('Code colle. Apercu en cours : verifie, puis publie toi-meme.');
    const preview = document.getElementById('wpPreview');
    if (preview) preview.click();                       // apercu seulement, jamais "Save"
  }

  run(false);
})();
"""
USERSCRIPT = USERSCRIPT_RAW.replace("%s", TEAM_TEMPLATE_JS % {
    "nohash": "banner('Ouvre ce formulaire depuis EVA Ligue Locale (Remplir sur Liquipedia).');return",
    "bad": "banner('Donnees illisibles.');return"}, 1)


# ---------------------------------------------------------------------------
# Interface graphique
# ---------------------------------------------------------------------------

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("EVA – Ligue locale")
        icon = next((p for p in (os.path.join(d, "EVA Ligue Locale.ico") for d in (app_dir(), getattr(sys, "_MEIPASS", "")))
                     if os.path.isfile(p)), "")
        if sys.platform.startswith("win") and icon:
            try:
                self.iconbitmap(default=icon)
            except tk.TclError:
                pass
        self.geometry("1150x740")
        self.minsize(820, 520)
        self.model = None
        self.wiki_page = None
        self.wiki_text = None
        self.loading = False
        self._busy = False
        self._keep_scroll = False
        self._link_count = 0
        self._setup_style()
        self._build_ui()
        self._queue = queue.Queue()
        self._poll_job = self.after(80, self._poll_queue)
        self.cities = {}
        self.follow_state = load_follow_state()
        self.new_months = []
        self._notified = set()
        self._popup = None
        self._recheck_job = None
        self._checking_teams = False
        self._batch = None  # préparation de tout un mois en cours
        self._startup_check_done = False  # au lancement : aucune analyse automatique des salles
        self._cities_job = self.after(200, self.load_cities)
        try:
            first_time = not load_config().get("assistant_fait")
        except ConfigError:
            first_time = False
        self._assistant_job = self.after(900, self.open_assistant) if first_time else None

    # -- communication avec le thread de chargement ------------------------------
    def _ui(self, fn, *args):
        """Demande au thread principal d'exécuter fn(*args) (Tkinter n'aime pas les autres threads)."""
        self._queue.put((fn, args))

    def _poll_queue(self):
        try:
            while True:
                fn, args = self._queue.get_nowait()
                try:
                    fn(*args)
                except Exception as e:  # une erreur ne doit jamais bloquer le programme
                    self.loading = False
                    self.busy(False)
                    self.load_btn.configure(state="normal")
                    self.set_status(f"Erreur inattendue : {e!r}")
        except queue.Empty:
            pass
        finally:
            try:
                self._poll_job = self.after(80, self._poll_queue)
            except tk.TclError:
                pass  # fenêtre fermée

    def destroy(self):
        if getattr(self, "_batch", None):
            self._batch["stop"].set()  # arrête la préparation en cours
        for job in (getattr(self, "_poll_job", None), getattr(self, "_recheck_job", None),
                    getattr(self, "_cities_job", None), getattr(self, "_assistant_job", None)):
            if job:
                try:
                    self.after_cancel(job)
                except tk.TclError:
                    pass
        super().destroy()

    # -- mise en place -------------------------------------------------------
    def _setup_style(self):
        style = ttk.Style(self)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        elif "clam" in style.theme_names():
            style.theme_use("clam")
        base = tkfont.nametofont("TkDefaultFont")
        self.f_base = base.actual()["family"]
        size = abs(base.actual()["size"]) or 10
        self.f_size = max(size, 10)
        linespace = tkfont.Font(family=self.f_base, size=self.f_size).metrics("linespace")
        style.configure("Treeview", rowheight=linespace + 8)
        style.configure("Treeview.Heading", font=(self.f_base, self.f_size, "bold"))

    def _build_ui(self):
        try:
            cfg = load_config()
        except ConfigError:
            cfg = copy.deepcopy(DEFAULT_CONFIG)
        self.auto_var = tk.BooleanVar(value=cfg.get("preparation_automatique", True) is not False)
        self.maps_var = tk.BooleanVar(value=True)

        # menus
        menubar = tk.Menu(self)
        m_file = tk.Menu(menubar, tearoff=False)
        m_file.add_command(label="Réglages…", command=self.open_settings)
        m_file.add_command(label="Ouvrir le fichier des réglages (avancé)", command=self.open_config)
        m_file.add_separator()
        m_file.add_command(label="Quitter", command=self.destroy)
        menubar.add_cascade(label="Fichier", menu=m_file)
        m_tools = tk.Menu(menubar, tearoff=False)
        m_tools.add_command(label="Script Chrome…", command=self._install_userscript)
        m_tools.add_command(label="Favori « Remplir modèle EVA »…", command=self._install_bookmarklet)
        m_tools.add_command(label="Recharger la liste des villes", command=self.load_cities)
        menubar.add_cascade(label="Outils", menu=m_tools)
        m_help = tk.Menu(menubar, tearoff=False)
        m_help.add_command(label="Assistant de démarrage…", command=self.open_assistant)
        m_help.add_command(label="Mode d'emploi", command=self.open_readme)
        m_help.add_command(label="À propos", command=lambda: messagebox.showinfo("À propos", (
            f"EVA Ligue Locale {APP_VERSION}\nPages Liquipedia des ligues locales EVA.\n\n"
            f"Empreinte du programme (SHA-256) :\n{program_fingerprint()}\n\n"
            "Si on t'a envoyé le programme, vérifie-le avec Windows (un fichier modifié pourrait afficher une "
            "fausse empreinte ici) : dans le dossier du programme, clic droit > « Ouvrir dans le Terminal », "
            "tape  Get-FileHash '.\\EVA Ligue Locale.pyw'  et compare avec l'empreinte donnée par l'auteur. "
            "(Ctrl+C copie ce message.)")))
        menubar.add_cascade(label="Aide", menu=m_help)
        self.config(menu=menubar)

        # barre d'état (en bas)
        self.status_var = tk.StringVar(value="Prêt.")
        status_bar = ttk.Frame(self)
        status_bar.pack(side="bottom", fill="x")
        self.progress = ttk.Progressbar(status_bar, mode="indeterminate", length=180)
        ttk.Label(status_bar, textvariable=self.status_var, padding=(10, 4), anchor="w").pack(
            side="left", fill="x", expand=True)
        self._busy = False

        # deux onglets : « Mois » (écran principal) et « Une ligue » (cas particuliers)
        self.main_nb = ttk.Notebook(self)
        self.main_nb.pack(fill="both", expand=True, padx=6, pady=(6, 0))
        self.month_tab = ttk.Frame(self.main_nb)
        self.main_nb.add(self.month_tab, text="Mois")
        self.league_tab = ttk.Frame(self.main_nb)
        self.main_nb.add(self.league_tab, text="Une ligue")
        self._build_month_tab(self.month_tab)

        top = ttk.Frame(self.league_tab, padding=(10, 10, 10, 6))
        top.pack(fill="x")
        ttk.Label(top, text="ID ou lien du tournoi :").pack(side="left")
        self.id_var = tk.StringVar()
        entry = ttk.Entry(top, textvariable=self.id_var)
        entry.pack(side="left", fill="x", expand=True, padx=8)
        entry.bind("<Return>", lambda e: self.load())
        ttk.Checkbutton(top, text="Détail des maps", variable=self.maps_var).pack(side="left", padx=(0, 8))
        self.load_btn = ttk.Button(top, text="Charger", command=self.load)
        self.load_btn.pack(side="left")
        self.open_btn = ttk.Button(top, text="Ouvrir la page", command=self.open_page, state="disabled")
        self.open_btn.pack(side="left", padx=(6, 0))

        # Ville : récupérer directement le nouveau mois de ligue locale
        row = ttk.Frame(self.league_tab, padding=(10, 0, 10, 6))
        row.pack(fill="x")
        ttk.Label(row, text="Ville :").pack(side="left")
        self.city_var = tk.StringVar()
        self.city_box = ttk.Combobox(row, textvariable=self.city_var, state="disabled", width=26)
        self.city_box.pack(side="left", padx=8)
        self.new_month_btn = ttk.Button(row, text="Nouveau mois", command=self.new_month, state="disabled")
        self.new_month_btn.pack(side="left")
        self.all_months_btn = ttk.Button(row, text="Tous les mois…", command=self.all_months, state="disabled")
        self.all_months_btn.pack(side="left", padx=6)
        self.notability_btn = ttk.Button(row, text="Notabilité…", command=self.notability, state="disabled")
        self.notability_btn.pack(side="left")
        self.city_info_var = tk.StringVar(value="Chargement de la liste des villes…")
        ttk.Label(row, textvariable=self.city_info_var, foreground="#555555").pack(side="left", padx=8)

        self.nb = ttk.Notebook(self.league_tab)
        self.nb.pack(fill="both", expand=True, padx=10, pady=(0, 6))

        self.txt_info = self._text_tab("Vue d'ensemble")

        frame = ttk.Frame(self.nb)
        bar = ttk.Frame(frame, padding=(0, 6))
        bar.pack(fill="x")
        ttk.Button(bar, text="Copier le code", command=self.copy_wiki).pack(side="left")
        # « Copier une section » : une entrée par section de la page (Infobox, Format, Prize Pool…)
        self.section_btn = ttk.Menubutton(bar, text="Copier une section")
        self.section_menu = tk.Menu(self.section_btn, tearoff=False, postcommand=self.fill_section_menu)
        self.section_btn.configure(menu=self.section_menu)
        self.section_btn.pack(side="left", padx=6)
        ttk.Button(bar, text="Copier et ouvrir l'édition", command=self.open_wiki_edit).pack(side="left")
        self.check_teams_btn = ttk.Button(bar, text="Vérifier les équipes", command=self.check_teams)
        self.check_teams_btn.pack(side="left", padx=6)
        ttk.Button(bar, text="Comparer avec Liquipedia", command=self.compare_wiki).pack(side="left")
        ttk.Button(bar, text="Regénérer", command=self.regen_wiki).pack(side="left", padx=6)
        ttk.Label(bar, text="Mois :").pack(side="left")
        self.month_var = tk.StringVar(value="Auto")
        self.month_box = ttk.Combobox(bar, textvariable=self.month_var, values=["Auto"] + MONTHS_EN,
                                      state="readonly", width=11)
        self.month_box.pack(side="left", padx=(4, 0))
        self.month_box.bind("<<ComboboxSelected>>", lambda e: self.regen_wiki())
        self.lp_page_var = tk.StringVar()
        ttk.Label(frame, textvariable=self.lp_page_var, font=(self.f_base, self.f_size, "bold")).pack(anchor="w")
        self.lp_notes_var = tk.StringVar()
        ttk.Label(frame, textvariable=self.lp_notes_var, foreground="#a15c00", wraplength=1050,
                  justify="left").pack(fill="x")
        self.txt_wiki = self._scrolled_text(frame, mono=True)
        self.nb.add(frame, text="Liquipedia")

        self.tree_stand = self._tree_tab(
            "Classements", ("Division", 190),
            [("team", "Équipe", 260, "w"), ("played", "J", 45, "center"), ("wins", "V", 45, "center"),
             ("draws", "N", 45, "center"), ("losses", "D", 45, "center"), ("sf", "SP", 50, "center"),
             ("sa", "SC", 50, "center"), ("diff", "+/-", 55, "center"), ("pts", "Pts", 55, "center")])
        self.tree_match = self._tree_tab(
            "Matchs", ("Division / Round", 190),
            [("date", "Date", 130, "center"), ("t1", "Équipe 1", 200, "e"), ("score", "Score", 70, "center"),
             ("t2", "Équipe 2", 200, "w"), ("maps", "Maps", 360, "w")])
        self.tree_teams = self._tree_tab(
            "Équipes", ("Équipe / Joueurs", 260),
            [("div", "Division", 180, "w"), ("rank", "Place", 70, "center"),
             ("nplayers", "Joueurs", 70, "center"), ("extra", "Infos", 360, "w")])

        frame = ttk.Frame(self.nb)
        bar = ttk.Frame(frame, padding=(0, 6))
        bar.pack(fill="x")
        ttk.Button(bar, text="Copier tout", command=self.copy_text).pack(side="left")
        ttk.Button(bar, text="Enregistrer en .txt", command=self.save_text).pack(side="left", padx=6)
        self.txt_plain = self._scrolled_text(frame, mono=True)
        self.nb.add(frame, text="Texte")

    def _scrolled_text(self, parent, mono=False):
        wrap = ttk.Frame(parent)
        wrap.pack(fill="both", expand=True)
        font = ("Consolas", self.f_size) if mono else (self.f_base, self.f_size + 1)
        txt = tk.Text(wrap, wrap="none" if mono else "word", font=font, relief="flat",
                      padx=14, pady=10, borderwidth=0, highlightthickness=0)
        ys = ttk.Scrollbar(wrap, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=ys.set)
        ys.pack(side="right", fill="y")
        if mono:
            xs = ttk.Scrollbar(wrap, orient="horizontal", command=txt.xview)
            txt.configure(xscrollcommand=xs.set)
            xs.pack(side="bottom", fill="x")
        txt.pack(side="left", fill="both", expand=True)
        txt.configure(state="disabled")
        return txt

    def _text_tab(self, title):
        frame = ttk.Frame(self.nb)
        txt = self._scrolled_text(frame)
        b, s = self.f_base, self.f_size
        txt.tag_configure("h1", font=(b, s + 9, "bold"), spacing3=2)
        txt.tag_configure("sub", font=(b, s + 1), foreground="#666666", spacing3=6)
        txt.tag_configure("h2", font=(b, s + 3, "bold"), spacing1=12, spacing3=4, foreground="#1a4d8f")
        txt.tag_configure("label", font=(b, s + 1, "bold"))
        txt.tag_configure("winner", font=(b, s + 1, "bold"), foreground="#1d7a3a")
        txt.tag_configure("link", foreground="#1a5fd0", underline=True)
        txt.tag_configure("muted", foreground="#666666")
        self.nb.add(frame, text=title)
        return txt

    def _tree_tab(self, title, first_col, columns):
        frame = ttk.Frame(self.nb)
        tree = ttk.Treeview(frame, columns=[c[0] for c in columns], show="tree headings")
        tree.heading("#0", text=first_col[0], anchor="w")
        tree.column("#0", width=first_col[1], stretch=False)
        for key, label, width, anchor in columns:
            tree.heading(key, text=label, anchor=anchor if anchor != "e" else "e")
            tree.column(key, width=width, anchor=anchor, stretch=(key in ("maps", "extra")))
        ys = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        xs = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        ys.pack(side="right", fill="y")
        xs.pack(side="bottom", fill="x")
        tree.pack(fill="both", expand=True)
        b, s = self.f_base, self.f_size
        tree.tag_configure("group", font=(b, s, "bold"), background="#e8eef7")
        tree.tag_configure("round", font=(b, s, "bold"))
        tree.tag_configure("first", background="#e3f4e6")
        tree.tag_configure("muted", foreground="#777777")
        self.nb.add(frame, text=title)
        return tree

    # -- chargement ----------------------------------------------------------
    def load(self):
        if self.loading:
            return
        text = self.id_var.get()
        target = extract_target(text)
        if not target:
            messagebox.showwarning("ID manquant", "Colle le lien d'un tournoi (competitive.eva.gg ou play.toornament.com,\n"
                                   "…/tournaments/<ID>/), le lien d'une salle (…/competitions/region/<ID>) ou juste l'ID.")
            return
        kind, xid = target
        source = detect_source(text)
        self.loading = True
        self.busy(True)
        self.load_btn.configure(state="disabled")
        self.set_status(f"Chargement de {xid}…")
        with_maps = self.maps_var.get()

        count_before = api_request_count()
        known = {c["id"]: c["leagues"] for c in self.cities.values() if c.get("id")}
        self.busy(True)

        def worker():
            try:
                if kind == "region":
                    leagues = fetch_region_leagues(xid, source or DEFAULT_SOURCE)
                    if not leagues:
                        raise ApiError("Aucune ligue trouvée pour cette salle.")
                    self._ui(self.pick_league, leagues)
                    return
                # le site du lien ; pour un ID seul : competitive.eva.gg puis play.toornament.com
                raw, not_found = None, None
                for src in ([source] if source else ["competitive", "toornament"]):
                    try:
                        raw = fetch_raw(xid, False, progress=lambda msg: self._ui(self.set_status, msg),
                                        source=src, known_leagues=known if src == "competitive" else None)
                        break
                    except ApiError as e:
                        if e.status != 404:
                            raise
                        not_found = e
                if raw is None:
                    if kind == "auto":  # ce n'est pas un tournoi : peut-être une salle
                        leagues = fetch_region_leagues(xid)
                        if leagues:
                            self._ui(self.pick_league, leagues)
                            return
                        raise ApiError("Tournoi introuvable sur competitive.eva.gg et sur play.toornament.com (404). "
                                       "Vérifie l'ID.", status=404)
                    raise not_found
                model = build_model(raw)
                model["info"]["requests"] = api_request_count() - count_before
                if with_maps and model["info"]["match_played"]:
                    # la ligue s'affiche tout de suite ; les maps arrivent ensuite
                    self._ui(self.show, model, True)
                    raw["match_details"] = fetch_match_details(
                        raw["matches"], raw.get("source"), lambda msg: self._ui(self.set_status, msg))
                    model = build_model(raw)
                    model["info"]["requests"] = api_request_count() - count_before
            except ApiError as e:
                self._ui(self.on_error, str(e))
            except Exception as e:  # erreur inattendue : on l'affiche plutôt que de planter
                self._ui(self.on_error, f"Erreur inattendue : {e!r}")
            else:
                self._ui(self.show, model)

        threading.Thread(target=worker, daemon=True).start()

    # -- villes ---------------------------------------------------------------
    def load_cities(self):
        def worker():
            try:
                cities = fetch_ll_cities()
            except ApiError as e:
                self._ui(self.city_info_var.set, f"Liste des villes indisponible ({e})")
            except Exception as e:
                self._ui(self.city_info_var.set, f"Liste des villes indisponible ({e!r})")
            else:
                self._ui(self.set_cities, cities)

        threading.Thread(target=worker, daemon=True).start()

    def set_cities(self, cities):
        self.cities = {c["name"]: c for c in cities if c["name"]}
        names = list(self.cities)
        self.city_box.configure(values=names, state="readonly" if names else "disabled")
        last = self.follow_state.get("derniere_ville")
        if not self.city_var.get() and last in self.cities:
            self.city_var.set(last)
        state = "normal" if names else "disabled"
        self.new_month_btn.configure(state=state)
        self.all_months_btn.configure(state=state)
        self.notability_btn.configure(state=state)
        self._mv_fill_months()
        self.city_info_var.set(f"{len(names)} villes" if names else "Aucune ville trouvée")

        # nouveaux mois depuis la dernière fois : +N sur le bouton et popup
        self.new_months, changed = find_new_months(cities, self.follow_state)
        if changed:
            save_follow_state(self.follow_state)
        self.update_badge()
        fresh = [n for n in self.new_months if n["league"]["id"] not in self._notified]
        if fresh:
            self._notified.update(n["league"]["id"] for n in fresh)
            self.show_new_months_popup()
        if self._startup_check_done:  # pas au lancement : seulement aux vérifications suivantes (toutes les 30 min)
            self._auto_tasks()
        else:
            self._startup_check_done = True
            if self.auto_var.get():
                self.city_info_var.set(f"{len(names)} villes – préparation auto : prochaine vérification dans 30 min")
        # nouvelle vérification toutes les 30 minutes tant que le programme est ouvert
        if self._recheck_job:
            self.after_cancel(self._recheck_job)
        self._recheck_job = self.after(RECHECK_MS, self.load_cities)

    def update_badge(self):
        n = len(self.new_months)
        self.new_month_btn.configure(text=f"Nouveau mois +{n}" if n else "Nouveau mois")

    def show_new_months_popup(self):
        if not self.new_months:
            return
        if self._popup is not None and self._popup.winfo_exists():
            self._popup.destroy()
        win = tk.Toplevel(self)
        self._popup = win
        n = len(self.new_months)
        win.title(f"+{n} nouveau mois" if n == 1 else f"+{n} nouveaux mois")
        win.transient(self)
        win.geometry("560x300")
        ttk.Label(win, padding=(12, 12, 12, 6), font=(self.f_base, self.f_size + 1, "bold"),
                  text=("Nouveau mois de ligue locale découvert :" if n == 1
                        else f"{n} nouveaux mois de ligue locale découverts :")).pack(anchor="w")
        frame = ttk.Frame(win, padding=(12, 0))
        frame.pack(fill="both", expand=True)
        lb = tk.Listbox(frame, font=(self.f_base, self.f_size + 1), activestyle="none")
        lb.pack(fill="both", expand=True)
        for item in self.new_months:
            lb.insert("end", f"{item['city']['name']}  —  {item['league']['name']}")
        lb.selection_set(0)

        def load_selected(event=None):
            sel = lb.curselection()
            if not sel:
                return
            item = self.new_months[sel[0]]
            win.destroy()
            self.city_var.set(item["city"]["name"])
            self.new_month()

        def mark_all_seen():
            for item in self.new_months:
                self.follow_state.setdefault("villes", {})[item["city"]["id"]] = {
                    "last_id": item["league"]["id"], "last_name": item["league"]["name"]}
            save_follow_state(self.follow_state)
            self.new_months = []
            self.update_badge()
            win.destroy()

        lb.bind("<Double-Button-1>", load_selected)
        bar = ttk.Frame(win, padding=12)
        bar.pack(fill="x")
        ttk.Button(bar, text="Charger", command=load_selected).pack(side="right")
        ttk.Button(bar, text="Plus tard", command=win.destroy).pack(side="right", padx=6)
        ttk.Button(bar, text="Tout marquer comme vu", command=mark_all_seen).pack(side="left")
        self.bell()
        win.lift()

    def _city_leagues(self, then):
        """Récupère à jour les ligues de la ville choisie puis appelle then(ville, ligues)."""
        city = self.cities.get(self.city_var.get())
        if not city:
            messagebox.showinfo("Ville", "Choisis d'abord une ville dans la liste.")
            return
        if self.loading:
            return
        self.loading = True
        self.busy(True)
        self.load_btn.configure(state="disabled")
        self.set_status(f"Recherche des ligues de {city['name']}…")

        def worker():
            try:
                leagues = fetch_region_leagues(city["id"])
                if not leagues:
                    raise ApiError(f"Aucune ligue trouvée pour {city['name']}.")
            except ApiError as e:
                self._ui(self.on_error, str(e))
            except Exception as e:
                self._ui(self.on_error, f"Erreur inattendue : {e!r}")
            else:
                self._ui(then, city, leagues)

        threading.Thread(target=worker, daemon=True).start()

    def new_month(self):
        self._city_leagues(self._open_new_month)

    def _open_new_month(self, city, leagues):
        self.loading = False
        self.busy(False)
        self.load_btn.configure(state="normal")
        newest, is_new, previous = check_new_month(city["id"], leagues, self.follow_state)
        self.follow_state["derniere_ville"] = city["name"]
        save_follow_state(self.follow_state)
        self.new_months = [n for n in self.new_months if n["city"]["id"] != city["id"]]  # vu : -1
        self.update_badge()
        if is_new and previous:
            msg = f"Nouveau mois pour {city['name']} : {newest['name']} (avant : {previous})"
        elif is_new:
            msg = f"Dernier mois pour {city['name']} : {newest['name']}"
        else:
            msg = f"Pas de nouveau mois pour {city['name']} : le plus récent est toujours {newest['name']}"
        self.city_info_var.set(msg)
        self.id_var.set(source_of(newest.get("source"))["page"].format(id=newest["id"]))
        self.load()

    def all_months(self):
        self._city_leagues(lambda city, leagues: self.pick_league(leagues))

    def pick_league(self, leagues):
        """Lien de salle : choisir la ligue (le mois) à charger."""
        self.loading = False
        self.busy(False)
        self.load_btn.configure(state="normal")
        region = leagues[0]["region"] or "cette salle"
        self.set_status(f"{len(leagues)} ligues trouvées pour {region} : choisis-en une.")

        win = tk.Toplevel(self)
        win.title(f"Ligues – {region}")
        win.transient(self)
        win.geometry("620x380")
        ttk.Label(win, text=f"Ligues de {region} (toutes les divisions de la ligue choisie sont chargées) :",
                  padding=(10, 10, 10, 4)).pack(anchor="w")
        frame = ttk.Frame(win, padding=(10, 0))
        frame.pack(fill="both", expand=True)
        lb = tk.Listbox(frame, font=(self.f_base, self.f_size + 1), activestyle="none")
        sb = ttk.Scrollbar(frame, orient="vertical", command=lb.yview)
        lb.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        lb.pack(fill="both", expand=True)
        for lg in leagues:
            dates = fmt_date(lg["start"]) if lg["start"] == lg["end"] else f"{fmt_date(lg['start'])} → {fmt_date(lg['end'])}"
            lb.insert("end", f"{lg['name']}   —   {dates}   —   {lg['status']}")
        lb.selection_set(0)
        lb.focus_set()

        def choose(event=None):
            sel = lb.curselection()
            if not sel:
                return
            lg = leagues[sel[0]]
            win.destroy()
            self.id_var.set(source_of(lg.get("source"))["page"].format(id=lg["id"]))
            self.load()

        lb.bind("<Double-Button-1>", choose)
        lb.bind("<Return>", choose)
        bar = ttk.Frame(win, padding=10)
        bar.pack(fill="x")
        ttk.Button(bar, text="Charger", command=choose).pack(side="right")
        ttk.Button(bar, text="Annuler", command=win.destroy).pack(side="right", padx=6)
        self._picker = win

    def set_status(self, msg):
        self.status_var.set(msg)
        if self._busy:  # « (3/24) » dans le message : avancement réel, sinon barre qui défile
            m = re.search(r"\((\d+)/(\d+)\)", msg or "")
            if m and int(m.group(2)) > 0:
                if str(self.progress.cget("mode")) != "determinate":
                    self.progress.stop()
                    self.progress.configure(mode="determinate")
                self.progress.configure(maximum=int(m.group(2)), value=int(m.group(1)))
            elif str(self.progress.cget("mode")) != "indeterminate":
                self.progress.configure(mode="indeterminate", value=0)
                self.progress.start(15)

    def busy(self, on):
        """Barre de progression pendant les chargements."""
        if on == self._busy:
            return
        self._busy = on
        if on:
            self.progress.configure(mode="indeterminate", value=0)
            self.progress.pack(side="right", padx=10)
            self.progress.start(15)
        else:
            self.progress.stop()
            self.progress.pack_forget()

    def on_error(self, msg):
        self.loading = False
        self.busy(False)
        self.load_btn.configure(state="normal")
        self.set_status(msg)
        messagebox.showerror("Erreur", msg)

    def show(self, model, partial=False):
        """Affiche une ligue. partial=True : les maps sont encore en train d'arriver."""
        same = bool(self.model) and self.model["info"].get("id") == model["info"].get("id")
        self.loading = partial
        self.load_btn.configure(state="disabled" if partial else "normal")
        self.open_btn.configure(state="normal")
        if not partial:
            self.busy(False)
        self._keep_scroll = same
        self.model = model
        self.title(f"EVA – {model['info']['name']}")
        self.fill_info(model)
        self.fill_standings(model)
        self.fill_matches(model)
        self.fill_teams(model)
        self._set_text(self.txt_plain, [(text_summary(model), ())])
        if not same:
            self.month_var.set("Auto")  # nouvelle ligue : mois détecté automatiquement
        # le menu ne propose que les mois où la salle a une ligue sur le site
        self.month_box.configure(values=["Auto"] + model["info"].get("available_months", MONTHS_EN))
        self.fill_wiki(model)
        self._keep_scroll = False
        info = model["info"]
        if partial:
            self.set_status(f"{info['name']} affiché. Chargement du détail des maps…")
            return
        requests_txt = f" ({info['requests']} requêtes envoyées au site)" if info.get("requests") else ""
        self.set_status(f"{info['name']} — {info['registered']} équipes, {len(model['divisions'])} division(s), "
                        f"{info['match_count']} matchs.{requests_txt}")

    # -- remplissage des onglets ---------------------------------------------
    def _set_text(self, txt, chunks):
        pos = txt.yview()[0] if getattr(self, "_keep_scroll", False) else 0.0
        state = str(txt.cget("state"))
        txt.configure(state="normal")
        txt.delete("1.0", "end")
        for content, tags in chunks:
            txt.insert("end", content, tags)
        txt.configure(state=state)
        if pos:
            txt.yview_moveto(pos)  # même ligue rechargée (maps arrivées) : on reste au même endroit

    def _link_tag(self, txt, url):
        self._link_count += 1
        tag = f"link{self._link_count}"
        txt.tag_bind(tag, "<Button-1>", lambda e, u=url: open_url(u))
        txt.tag_bind(tag, "<Enter>", lambda e: txt.configure(cursor="hand2"))
        txt.tag_bind(tag, "<Leave>", lambda e: txt.configure(cursor=""))
        return ("link", tag)

    def fill_info(self, model):
        info, txt = model["info"], self.txt_info
        sub = " · ".join(x for x in (info["circuit"], info["region"], info["season"]) if x)
        chunks = [(info["name"] + "\n", ("h1",))]
        if sub:
            chunks.append((sub + "\n", ("sub",)))
        chunks.append(("Informations\n", ("h2",)))
        for label, val in info_rows(info):
            chunks += [(f"{label} : ", ("label",)), (f"{val}\n", ())]
        if info["format"]:
            chunks.append(("Format\n", ("h2",)))
            chunks += [(f"•  {l}\n", ()) for l in info["format"]]
        if info["winners"]:
            chunks.append(("Vainqueurs\n", ("h2",)))
            for d, team, pts in info["winners"]:
                chunks += [(f"{d} : ", ("label",)), (team, ("winner",)), (f"  ({fmt_num(pts)} pts)\n", ("muted",))]
        chunks.append(("Liens\n", ("h2",)))
        for label, url in link_rows(info):
            # seuls les liens web sont cliquables ; le reste est affiché comme simple texte
            link = (url, self._link_tag(txt, url)) if is_safe_url(url) else (f"{url}  (lien non web, non cliquable)", ("muted",))
            chunks += [(f"{label} : ", ("label",)), link, ("\n", ())]
        if info["description"]:
            chunks += [("Description\n", ("h2",)), (info["description"] + "\n", ())]
        if info["rules"]:
            chunks += [("Règles\n", ("h2",)), (info["rules"] + "\n", ())]
        self._set_text(txt, chunks)

    def fill_standings(self, model):
        tree = self.tree_stand
        tree.delete(*tree.get_children())
        any_row = False
        for d in model["divisions"]:
            if not d["standings"]:
                continue
            any_row = True
            parent = tree.insert("", "end", text=d["label"], open=True, tags=("group",))
            for i, r in enumerate(d["standings"]):
                tags = ("first",) if i == 0 and r["played"] else ()
                tree.insert(parent, "end", text=f"   {fmt_num(r['rank'])}", tags=tags, values=(
                    r["team"], fmt_num(r["played"]), fmt_num(r["wins"]), fmt_num(r["draws"]),
                    fmt_num(r["losses"]), fmt_num(r["score_for"]), fmt_num(r["score_against"]),
                    fmt_diff(r["score_diff"]), fmt_num(r["points"])))
        if not any_row:
            tree.insert("", "end", text="Aucun classement pour l'instant", tags=("muted",))

    def fill_matches(self, model):
        tree = self.tree_match
        tree.delete(*tree.get_children())
        any_row = False
        for d in model["divisions"]:
            if not d["rounds"]:
                continue
            any_row = True
            parent = tree.insert("", "end", text=d["label"], open=True, tags=("group",))
            for r in d["rounds"]:
                rid = tree.insert(parent, "end", text=r["name"], open=True, tags=("round",))
                for m in r["matches"]:
                    a, b = m["sides"]
                    maps = maps_text(m) or ("" if m["status"] == "completed" else m["status_fr"])
                    tree.insert(rid, "end", text="", values=(m["date"], a["name"], score_text(m), b["name"], maps))
        if not any_row:
            tree.insert("", "end", text="Aucun match pour l'instant", tags=("muted",))

    def fill_teams(self, model):
        tree = self.tree_teams
        tree.delete(*tree.get_children())
        for t in model["teams"]:
            extra = " · ".join(f"{k} : {v}" for k, v in t["extras"])
            parent = tree.insert("", "end", text=t["name"], open=False, tags=("group",), values=(
                t["division"] or "—", ordinal_fr(t["rank"]) if t["rank"] else "—", len(t["players"]), extra))
            for p in t["players"]:
                tree.insert(parent, "end", text=f"   {p}")
        if not model["teams"]:
            tree.insert("", "end", text="Aucune équipe inscrite", tags=("muted",))

    def fill_wiki(self, model=None):
        model = model or self.model
        if not model:
            return False
        try:
            cfg = load_config()
        except ConfigError as e:
            self.lp_notes_var.set(f"⚠ {e}")
            messagebox.showerror("Réglages", f"{e}\n\nCorrige ce fichier (Fichier > Réglages) :\n{CONFIG_PATH}")
            return False
        page, text, notes = liquipedia_page(model, cfg, self.month_var.get())
        self.wiki_page, self.wiki_text = page, text
        self.lp_page_var.set(f"Page: {page}")
        self.lp_notes_var.set("\n".join(f"⚠ {n}" for n in notes))
        self._set_text(self.txt_wiki, [(text, ())])
        return True

    # -- actions -------------------------------------------------------------
    # -- Copy section ---------------------------------------------------------
    def fill_section_menu(self):
        self.section_menu.delete(0, "end")
        sections = split_sections(self.wiki_text) if self.wiki_text else []
        if not sections:
            self.section_menu.add_command(label="(charge d'abord une ligue)", state="disabled")
        for title, text in sections:
            self.section_menu.add_command(label=title, command=lambda t=title, x=text: self.copy_section(t, x))

    def copy_section(self, title, text):
        self.clipboard_clear()
        self.clipboard_append(text)
        self.set_status(f"Section « {title} » copiée : colle-la dans la page d'édition.")

    # -- Check teams ----------------------------------------------------------
    def page_team_names(self):
        """{nom sur le site: nom utilisé dans la page} pour toutes les équipes de la page."""
        try:
            cfg = load_config()
        except ConfigError:
            cfg = copy.deepcopy(DEFAULT_CONFIG)
        return model_team_names(self.model, cfg), cfg

    # -- automatisation ----------------------------------------------------------
    def _toggle_auto(self):
        try:
            save_setting("preparation_automatique", bool(self.auto_var.get()))
        except (ConfigError, OSError) as e:
            messagebox.showerror("Réglages", str(e))
            return
        self.set_status("Préparation automatique activée : le mois sera préparé tout seul quand ses ligues "
                        "seront terminées." if self.auto_var.get() else "Préparation automatique désactivée.")
        if self.auto_var.get():
            self._auto_tasks()

    def _auto_tasks(self):
        """Toutes les 30 minutes (jamais au lancement) : prépare le mois terminé, ou revérifie une fois
        par jour les salles qui n'avaient pas mis leurs infos à jour."""
        if not self.auto_var.get() or self._batch is not None or self.loading or not self.cities:
            return
        try:
            cfg = load_config()
        except ConfigError:
            return
        auto = self.follow_state.setdefault("auto", auto_state({}))
        try:
            pause = to_int(cfg.get("pause_auto_minutes", 2), 0, 30)
        except ValueError:
            pause = 2
        key = auto_month_to_prepare(self.cities.values(), auto["prepared"])
        if key:
            auto["prepared"] = (auto["prepared"] + [month_label(key)])[-24:]
            save_follow_state(self.follow_state)
            targets, missing = self._month_targets(self.cities.values(), key)
            if targets or missing:
                self.set_status(f"Préparation automatique de {month_title(key)}…")
                self._run_month(key, targets, missing, pause * 60, True, mode="auto")
            return
        # salles en retard du dernier mois préparé : une revérification par jour, en arrière-plan
        if not auto["prepared"] or time.time() - auto["last_recheck"] < AUTO_RECHECK_HOURS * 3600:
            return
        label = auto["prepared"][-1]
        names = set(auto["incomplete"].get(label) or [])
        if not names:
            return
        auto["last_recheck"] = time.time()
        save_follow_state(self.follow_state)
        key = (int(label[:4]), int(label[5:]))
        cities = [c for c in self.cities.values() if c["name"] in names]
        targets, missing = self._month_targets(cities, key)
        if targets or missing:
            self._run_month(key, targets, missing, 0, True, mode="recheck", before=names)

    def _show_diff(self, parent, title, pages):
        """pages : [(libellé, nom de la page, texte sur Liquipedia ou None, texte préparé)]."""
        win = tk.Toplevel(parent)
        win.title(f"Différences – {title}")
        win.geometry("1000x620")
        txt = tk.Text(win, wrap="none", font=("Consolas", self.f_size))
        sb = ttk.Scrollbar(win, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=sb.set)
        ttk.Label(win, padding=(10, 6), wraplength=960, justify="left", text=(
            "En rouge (-) : ce qui est sur Liquipedia. En vert (+) : ce que le programme a préparé. "
            "Les ajouts faits à la main sur Liquipedia apparaissent en rouge : garde-les si tu remplaces la page.")
                  ).pack(fill="x")
        sb.pack(side="right", fill="y")
        txt.pack(fill="both", expand=True, padx=(10, 0), pady=(0, 10))
        txt.tag_configure("head", font=(self.f_base, self.f_size + 1, "bold"))
        txt.tag_configure("del", foreground="#b42318", background="#fdecea")
        txt.tag_configure("add", foreground="#05603a", background="#e6f4ea")
        txt.tag_configure("info", foreground="#555555")
        for label, page, current, generated in pages:
            status = publish_status(current, generated)
            txt.insert("end", f"{label} – {page} : {status}\n", "head")
            if status == PUB_NEW:
                txt.insert("end", "La page n'existe pas encore sur Liquipedia.\n\n", "info")
                continue
            if status == PUB_SAME:
                txt.insert("end", "Identique à la page publiée : rien à faire.\n\n", "info")
                continue
            for line in wikitext_diff(current, generated).split("\n"):
                tag = ("info" if line.startswith(("---", "+++", "@@")) else
                       "del" if line.startswith("-") else "add" if line.startswith("+") else "")
                txt.insert("end", line + "\n", tag)
            txt.insert("end", "\n")
        txt.configure(state="disabled")
        return win

    def _install_userscript(self, parent=None):
        self.clipboard_clear()
        self.clipboard_append(USERSCRIPT)
        messagebox.showinfo("Script Chrome", (
            "Le script est copié. Il colle tout seul le code dans Liquipedia quand le programme ouvre une page "
            "(page d'édition : code collé puis aperçu ; modèle d'équipe : formulaire rempli). "
            "Il ne publie jamais rien : c'est toi qui cliques sur « Save » ou « Create templates ».\n\n"
            "1. Installe l'extension Tampermonkey depuis le Chrome Web Store.\n"
            "2. Si Chrome le demande : chrome://extensions > Tampermonkey > Détails > active "
            "« Autoriser les scripts utilisateur ».\n"
            "3. Icône Tampermonkey > « Créer un script… » > Ctrl+A puis Ctrl+V > Ctrl+S.\n\n"
            "Pour coller les pages tout seul, Chrome demande d'autoriser Liquipedia à lire le presse-papiers. "
            "Cette autorisation vaut pour toute la page Liquipedia (publicités comprises) : si tu préfères la "
            "refuser, tu colleras toi-même avec Ctrl+V. Les modèles d'équipe n'en ont pas besoin."),
            parent=parent or self)

    def _fill_team_template(self, t):
        """Ouvre le formulaire de Liquipedia avec les valeurs du modèle dans l'adresse (sans presse-papiers)."""
        open_url(team_template_url(t))
        msg = (f"« {t['name']} » prêt : sur la page Liquipedia, le formulaire se remplit (script Chrome) ou clique "
               "sur ton favori « Remplir modèle EVA », vérifie, puis « Create templates ».")
        self.set_status(msg)
        return msg

    def _install_bookmarklet(self, parent=None):
        self.clipboard_clear()
        self.clipboard_append(TEAM_TEMPLATE_BOOKMARKLET)
        messagebox.showinfo("Installer le favori", (
            "Le code du favori est copié. Dans Chrome :\n\n"
            "1. Ctrl+Maj+O (gestionnaire de favoris)\n"
            "2. Menu ⋮ en haut à droite > « Ajouter un favori »\n"
            "3. Nom : Remplir modèle EVA\n"
            "4. URL : colle (Ctrl+V), puis Enregistrer\n\n"
            "Affiche la barre de favoris avec Ctrl+Maj+B. Le favori n'a pas besoin du presse-papiers : "
            "il lit les valeurs dans l'adresse ouverte par « Remplir sur Liquipedia ».\n\n"
            "Le favori remplit seulement le formulaire : c'est toi qui cliques sur « Create templates »."),
            parent=parent or self)

    # ======================================================================
    # Écran « Mois » : toutes les villes du mois, leur statut et ce qu'il reste à faire
    # ======================================================================
    def _month_targets(self, cities, key):
        """(ville, ligue) des villes qui ont une ligue ce mois-là, et les villes qui en avaient une
        le mois d'avant mais pas celui-ci (ligue pas encore créée sur le site)."""
        y, n = key
        prev = (y, n - 1) if n > 1 else (y - 1, 12)
        targets, missing = [], []
        for city in sorted(cities, key=lambda c: c["name"].lower()):
            month_lg = next((lg for lg in city["leagues"] if (league_year(lg), league_month(lg)) == key), None)
            if month_lg:
                targets.append((city, month_lg))
            elif any((league_year(lg), league_month(lg)) == prev for lg in city["leagues"]):
                missing.append(city)
        return targets, missing

    def _build_month_tab(self, tab):
        head = ttk.Frame(tab, padding=(10, 8, 10, 4))
        head.pack(fill="x")
        ttk.Label(head, text="Mois :").pack(side="left")
        self.mv_month_var = tk.StringVar()
        self.mv_month_box = ttk.Combobox(head, textvariable=self.mv_month_var, state="disabled", width=26)
        self.mv_month_box.pack(side="left", padx=(6, 10))
        self.mv_month_box.bind("<<ComboboxSelected>>", lambda e: self._mv_select_month())
        self.mv_prepare_btn = ttk.Button(head, text="Préparer le mois", command=self.mv_prepare, state="disabled")
        self.mv_prepare_btn.pack(side="left")
        self.mv_stop_btn = ttk.Button(head, text="Arrêter", command=self.mv_stop, state="disabled")
        self.mv_stop_btn.pack(side="left", padx=6)
        self.mv_recheck_btn = ttk.Button(head, text="Revérifier sur Liquipedia", command=self.mv_recheck_liquipedia,
                                         state="disabled")
        self.mv_recheck_btn.pack(side="left")
        ttk.Checkbutton(head, text="Préparation automatique", variable=self.auto_var,
                        command=self._toggle_auto).pack(side="left", padx=12)
        more = ttk.Menubutton(head, text="Plus ▾")
        self.mv_more_menu = tk.Menu(more, tearoff=False)
        self.mv_more_menu.add_command(label="Copier tous les messages aux référents", command=self.mv_copy_all_messages)
        self.mv_more_menu.add_command(label="Enregistrer toutes les pages dans un dossier…", command=self.mv_save_all)
        self.mv_more_menu.add_separator()
        self.mv_more_menu.add_command(label="Script Chrome…", command=self._install_userscript)
        self.mv_more_menu.add_command(label="Favori « Remplir modèle EVA »…", command=self._install_bookmarklet)
        more.configure(menu=self.mv_more_menu)
        more.pack(side="right")
        ttk.Button(head, text="Modèles à créer…", command=lambda: self._show_templates(self.mv_label())).pack(
            side="right", padx=6)

        line = ttk.Frame(tab, padding=(10, 0, 10, 4))
        line.pack(fill="x")
        self.mv_info_var = tk.StringVar(value="Chargement de la liste des villes…")
        info = ttk.Label(line, textvariable=self.mv_info_var, anchor="w", justify="left")
        self.mv_progress = ttk.Progressbar(line, mode="determinate", length=220)
        self.mv_progress.pack(side="right", anchor="n", pady=(2, 0))
        info.pack(side="left", fill="x", expand=True)
        # le texte va à la ligne au lieu d'être coupé
        line.bind("<Configure>", lambda e: info.configure(wraplength=max(300, e.width - 250)))

        cols = (("ville", "Ville", 110, "w"), ("page", "Page du mois", 230, "w"),
                ("classement", "Classement", 250, "w"), ("modeles", "Modèles", 80, "center"),
                ("p_page", "Page", 70, "center"), ("p_rank", "Class.", 70, "center"), ("statut", "Statut", 380, "w"))
        wrap = ttk.Frame(tab)
        wrap.pack(fill="both", expand=True, padx=10)
        self.mv_tree = ttk.Treeview(wrap, columns=[c[0] for c in cols], show="headings", selectmode="browse")
        for key, title, width, anchor in cols:
            self.mv_tree.heading(key, text=title, anchor=anchor)
            self.mv_tree.column(key, width=width, anchor=anchor, stretch=key in ("statut", "classement"))
        ys = ttk.Scrollbar(wrap, orient="vertical", command=self.mv_tree.yview)
        self.mv_tree.configure(yscrollcommand=ys.set)
        ys.pack(side="right", fill="y")
        self.mv_tree.pack(fill="both", expand=True)
        for tag, bg in (("ok", "#dff3e4"), ("todo", "#fff1d6"), ("bad", "#fde2e1"), ("busy", "#e3ecfa")):
            self.mv_tree.tag_configure(tag, background=bg, foreground="#1d1d1d")
        self.mv_tree.tag_configure("idle", foreground="#666666")
        self.mv_tree.bind("<<TreeviewSelect>>", lambda e: self._mv_details())
        self.mv_tree.bind("<Double-1>", lambda e: self.mv_open("page"))
        self.mv_tree.bind("<Return>", lambda e: self.mv_open("page"))
        for seq in ("<Button-3>", "<Button-2>"):
            self.mv_tree.bind(seq, self._mv_menu)
        ttk.Label(tab, padding=(10, 4, 10, 0), foreground="#555555", text=(
            "Vert : à jour sur Liquipedia. Orange : à publier. Rouge : infos manquantes sur le site. "
            "Clic droit sur une ville pour tout ce qu'on peut faire ; double-clic : copier et ouvrir la page.")
                  ).pack(fill="x")
        self.mv_details = tk.Text(tab, height=7, wrap="word", font=(self.f_base, self.f_size), relief="flat",
                                  padx=10, pady=6)
        self.mv_details.pack(fill="x", padx=10, pady=(4, 8))
        self.mv_details.configure(state="disabled")
        self.mv_key = None
        self.mv_results, self.mv_issues, self.mv_status = {}, {}, {}
        self.mv_missing, self.mv_templates, self.mv_hnotes = {}, {}, {}

    # -- données d'une ville : ce qui a été préparé dans cette session, sinon le résumé enregistré --------
    def mv_label(self):
        return month_label(self.mv_key) if self.mv_key else ""

    def _mv_summary(self, label):
        return self.follow_state.setdefault("mois", {}).get(label) or {}

    def _mv_view(self, label, iid):
        """Ce qu'on sait d'une ville pour ce mois : pages, statut Liquipedia, modèles, infos manquantes."""
        res = self.mv_results.get(label, {}).get(iid)
        iss = self.mv_issues.get(label, {}).get(iid)
        summ = self._mv_summary(label).get(iid) or {}
        transient = self.mv_status.get(label, {}).get(iid)
        if res:
            pub = res.get("published") or {}
            missing_all = self.mv_missing.get(label)
            missing = (sorted({n for n in res["teams"].values() if n in missing_all}, key=str.lower)
                       if missing_all is not None else None)
            page, rank = res["page"], res["rank_page"]
        else:
            pub = {"page": summ.get("pub_page"), "rank": summ.get("pub_rank")}
            missing = summ.get("missing")
            page, rank = summ.get("page", ""), summ.get("rank_page", "")
            if transient is None:
                transient = summ.get("status") or None
        issues = iss["issues"] if iss else (summ.get("issues") or [] if not res else [])
        short = (iss or {}).get("short") or ("" if res else summ.get("short", ""))
        return {"res": res, "page": page, "rank": rank, "pub": pub, "missing": missing, "issues": issues,
                "short": short, "transient": transient,
                "url": (iss or {}).get("url") or (res or {}).get("url") or summ.get("url", "")}

    def _mv_row_values(self, label, iid, city_name):
        v = self._mv_view(label, iid)
        ok = "✓ OK"
        def check(status):
            return ok if status == PUB_SAME else "à créer" if status == PUB_NEW else "à MAJ" if status == PUB_DIFF else "–"
        modeles = "–" if v["missing"] is None else (ok if not v["missing"] else f"{len(v['missing'])} à créer")
        p_page, p_rank = check(v["pub"].get("page")), check(v["pub"].get("rank"))
        prepared = bool(v["page"])
        all_ok = prepared and p_page == ok and p_rank == ok and modeles in (ok, "–")
        todo = []  # ce qu'il reste à faire sur Liquipedia pour cette ville
        if prepared:
            if v["missing"]:
                todo.append(f"{len(v['missing'])} modèle(s) à créer")
            if p_page not in (ok, "–"):
                todo.append(f"page {v['pub']['page']}")
            if p_rank not in (ok, "–"):
                todo.append(f"classement {v['pub']['rank']}")
        if v["transient"] in ("Chargement…", "En attente"):
            status, tag = v["transient"], "busy"
        elif v["issues"]:
            n_issues = len(v["issues"])
            status = f"Incomplète : {v['short'] or str(n_issues) + ' info(s) manquante(s)'}"
            status += (" – " + ", ".join(todo)) if todo else ""
            tag = "bad"
        elif v["transient"]:
            status = v["transient"]
            tag = "bad" if v["transient"].startswith("Erreur") else "idle"
        elif all_ok:
            status, tag = "À jour sur Liquipedia", "ok"
        elif prepared:
            status, tag = ("À faire : " + ", ".join(todo)) if todo else "Prête", "todo"
        else:
            status, tag = "Pas encore préparée", "idle"
        return (title_case(city_name), v["page"], v["rank"], modeles, p_page, p_rank, status), tag

    def _mv_refresh_row(self, label, iid):
        if label != self.mv_label() or not self.mv_tree.exists(iid):
            return
        values, tag = self._mv_row_values(label, iid, self.mv_rows[iid]["city"]["name"])
        self.mv_tree.item(iid, values=values, tags=(tag,))

    def _mv_refresh_all(self):
        for iid in self.mv_tree.get_children():
            self._mv_refresh_row(self.mv_label(), iid)
        self._mv_details()
        self._mv_counts()

    def _mv_counts(self):
        if self._batch is not None and self._batch["label"] == self.mv_label():
            return  # pendant une préparation : la ligne d'info montre l'avancement
        tags = [self.mv_tree.item(i, "tags")[0] for i in self.mv_tree.get_children() if self.mv_tree.item(i, "tags")]
        if not tags:
            return
        self.mv_info_var.set(f"{len(tags)} ville(s) : {tags.count('ok')} à jour, {tags.count('todo')} à publier, "
                             f"{tags.count('bad')} avec des infos manquantes ou une erreur, "
                             f"{tags.count('idle')} sans rien à faire pour l'instant.")

    # -- choix du mois ----------------------------------------------------------------------------
    def _mv_fill_months(self):
        by_month = {}
        for city in self.cities.values():
            for lg in city["leagues"]:
                n, y = league_month(lg), league_year(lg)
                if n and y:
                    by_month.setdefault((y, n), {}).setdefault(city["name"], lg)
        keys = sorted(by_month, reverse=True)
        self.mv_month_keys = {}
        for key in keys:
            count = len(by_month[key])
            self.mv_month_keys[f"{month_title(key)} ({count} ville{'s' if count > 1 else ''})"] = key
        self.mv_month_box.configure(values=list(self.mv_month_keys), state="readonly" if keys else "disabled")
        self.mv_prepare_btn.configure(state="normal" if keys else "disabled")
        if not keys:
            self.mv_info_var.set("Aucune ligue locale trouvée sur le site.")
            return
        if self.mv_key not in keys:  # par défaut : le mois le plus récent déjà commencé
            started = [k for k in keys if any(lg.get("status") not in (STATUS_FR["pending"], "pending")
                                              for lg in by_month[k].values())]
            self.mv_key = started[0] if started else keys[0]
        self.mv_month_var.set(next(lab for lab, k in self.mv_month_keys.items() if k == self.mv_key))
        self._mv_fill_rows()

    def _mv_select_month(self):
        key = getattr(self, "mv_month_keys", {}).get(self.mv_month_var.get())
        if key and key != self.mv_key:
            self.mv_key = key
            self._mv_fill_rows()

    def _mv_fill_rows(self):
        tree = self.mv_tree
        tree.delete(*tree.get_children())
        self.mv_rows = {}
        label = self.mv_label()
        targets, missing = self._month_targets(self.cities.values(), self.mv_key)
        for city, lg in targets:
            self.mv_rows[lg["id"]] = {"city": city, "league": lg}
        for city in missing:
            iid = f"ville-{city['id']}"
            self.mv_rows[iid] = {"city": city, "league": None}
            issues = self.mv_issues.setdefault(label, {})
            if iid not in issues and not self._mv_summary(label).get(iid):
                issues[iid] = {"city": city["name"], "url": region_url(city["id"]), "short": "ligue du mois pas créée",
                               "issues": [f"la ligue de {month_title_fr(self.mv_key)} n'est pas encore créée sur le site"]}
        for iid, row in sorted(self.mv_rows.items(), key=lambda kv: kv[1]["city"]["name"].lower()):
            values, tag = self._mv_row_values(label, iid, row["city"]["name"])
            tree.insert("", "end", iid=iid, values=values, tags=(tag,))
        self.mv_recheck_btn.configure(state="normal" if self.mv_results.get(label) else "disabled")
        self._mv_details()
        self._mv_counts()

    # -- détails, menu du clic droit ---------------------------------------------------------------
    def _mv_selected(self):
        sel = self.mv_tree.selection()
        return sel[0] if sel else None

    def _mv_details(self):
        iid = self._mv_selected()
        lines = []
        if iid and iid in self.mv_rows:
            label = self.mv_label()
            v = self._mv_view(label, iid)
            name = title_case(self.mv_rows[iid]["city"]["name"])
            lines.append(f"{name} : {v['page'] or 'page pas encore préparée'}"
                         + (f" et {v['rank']}" if v["rank"] else ""))
            if v["pub"].get("page"):
                lines.append(f"Sur Liquipedia : page du mois {v['pub']['page']}, classement {v['pub'].get('rank')}"
                             + (" (clic droit > « Voir les différences »)" if PUB_DIFF in v["pub"].values() and v["res"]
                                else ""))
            if v["missing"]:
                lines.append("Modèles d'équipe à créer : " + ", ".join(v["missing"]))
            if v["issues"]:
                lines.append("Infos manquantes sur le site (clic droit > « Copier le message au référent ») :")
                lines += [f"  – {x}" for x in v["issues"]]
            res = v["res"]
            if res and res.get("renamed"):
                lines.append("Même nom qu'une équipe d'une autre ville : "
                             + ", ".join(f"{a} → {b}" for a, b in sorted(res["renamed"].items())))
            if res:
                lines += [f"• {n}" for n in res["notes"] + res["rank_notes"]]
            elif v["page"]:
                lines.append("Pour copier les pages, prépare le mois (les pages ne sont pas gardées entre deux "
                             "lancements du programme).")
            if v["transient"] and v["transient"].startswith("Erreur"):
                lines.append(v["transient"])
        txt = self.mv_details
        txt.configure(state="normal")
        txt.delete("1.0", "end")
        txt.insert("1.0", "\n".join(lines))
        txt.configure(state="disabled")

    def _mv_menu(self, event):
        iid = self.mv_tree.identify_row(event.y)
        if not iid:
            return
        self.mv_tree.selection_set(iid)
        self.mv_tree.focus(iid)
        menu = self._mv_build_menu(iid)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _mv_build_menu(self, iid):
        """Menu du clic droit : tout ce qu'on peut faire pour cette ville."""
        label = self.mv_label()
        v = self._mv_view(label, iid)
        row = self.mv_rows[iid]
        menu = tk.Menu(self, tearoff=False)
        if v["res"]:
            menu.add_command(label="Copier et ouvrir la page", command=lambda: self.mv_open("page"))
            menu.add_command(label="Copier et ouvrir le classement", command=lambda: self.mv_open("rank"))
            menu.add_command(label="Copier la page", command=lambda: self.mv_copy("page"))
            menu.add_command(label="Copier le classement", command=lambda: self.mv_copy("rank"))
            if v["res"].get("published"):
                menu.add_command(label="Voir les différences avec Liquipedia", command=self.mv_diff)
            menu.add_separator()
        if v["missing"]:
            menu.add_command(label=f"Créer les modèles d'équipe ({len(v['missing'])})…",
                             command=lambda: self._show_templates(label, row["city"]["name"]))
        if v["issues"]:
            menu.add_command(label="Copier le message au référent", command=self.mv_copy_message)
        if row["league"]:
            menu.add_command(label="Recharger cette ville" if v["page"] else "Préparer cette ville",
                             command=lambda: self.mv_prepare(only=[iid]))
            menu.add_command(label="Ouvrir la ligue sur le site EVA", command=lambda: open_url(league_url(row["league"])))
            menu.add_command(label="Ouvrir dans l'onglet « Une ligue »",
                             command=lambda: self.open_in_league_tab(league_url(row["league"])))
        else:
            menu.add_command(label="Ouvrir la salle sur le site EVA", command=lambda: open_url(region_url(row["city"]["id"])))
        return menu

    # -- actions sur une ville -------------------------------------------------------------------------
    def _mv_res_or_warn(self):
        res = self.mv_results.get(self.mv_label(), {}).get(self._mv_selected() or "")
        if not res:
            messagebox.showinfo("Mois", "Choisis une ville préparée dans la liste (prépare le mois si besoin).")
        return res

    def mv_copy(self, kind):
        res = self._mv_res_or_warn()
        if res:
            self.clipboard_clear()
            self.clipboard_append(res["text"] if kind == "page" else res["rank_text"])
            self.set_status(f"Copié : {res['page'] if kind == 'page' else res['rank_page']}.")

    def mv_open(self, kind):
        res = self.mv_results.get(self.mv_label(), {}).get(self._mv_selected() or "")
        if not res:
            return
        page = res["page"] if kind == "page" else res["rank_page"]
        self.clipboard_clear()
        self.clipboard_append(res["text"] if kind == "page" else res["rank_text"])
        open_url(LIQUIPEDIA_EDIT_URL.format(page=urllib.parse.quote(page)))
        self.set_status(f"Code de {page} copié : avec le script Chrome il se colle tout seul ; sinon clique dans "
                        "la zone de texte de Liquipedia, Ctrl+V, puis « Show preview ».")

    def mv_diff(self):
        res = self._mv_res_or_warn()
        if res and res.get("published"):
            self._show_diff(self, title_case(res["city"]),
                            [("Page du mois", res["page"], res["current"]["page"], res["text"]),
                             ("Classement", res["rank_page"], res["current"]["rank"], res["rank_text"])])

    def _mv_message(self, label, iid):
        v = self._mv_view(label, iid)
        if not v["issues"]:
            return None
        try:
            cfg = load_config()
        except ConfigError:
            cfg = copy.deepcopy(DEFAULT_CONFIG)
        city = self.mv_rows[iid]["city"]["name"] if iid in self.mv_rows else ""
        return referent_message(city, month_title_fr(self.mv_key), v["issues"], v["url"],
                                lookup(cfg.get("referents"), city) or "")

    def mv_copy_message(self):
        iid = self._mv_selected()
        msg = self._mv_message(self.mv_label(), iid) if iid else None
        if not msg:
            messagebox.showinfo("Mois", "Choisis une ville avec des infos manquantes (en rouge).")
            return
        self.clipboard_clear()
        self.clipboard_append(msg)
        self.set_status(f"Message pour le référent de {title_case(self.mv_rows[iid]['city']['name'])} copié.")

    def mv_copy_all_messages(self):
        label = self.mv_label()
        parts = []
        for iid in self.mv_tree.get_children():
            msg = self._mv_message(label, iid)
            if msg:
                parts.append(f"=== {self.mv_rows[iid]['city']['name']} ===\n{msg}")
        if not parts:
            messagebox.showinfo("Mois", "Aucune ville avec des infos manquantes pour ce mois.")
            return
        self.clipboard_clear()
        self.clipboard_append("\n\n".join(parts))
        self.set_status(f"{len(parts)} message(s) pour les référents copié(s).")

    def mv_save_all(self):
        results = list(self.mv_results.get(self.mv_label(), {}).values())
        if not results:
            messagebox.showinfo("Mois", "Prépare d'abord le mois.")
            return
        folder = filedialog.askdirectory(parent=self, title="Dossier où enregistrer les pages")
        if not folder:
            return
        try:
            n = save_pages_to_folder(results, folder)
        except OSError as e:
            messagebox.showerror("Mois", f"Enregistrement impossible : {e}")
            return
        self.set_status(f"{n} pages enregistrées dans {folder}")

    def open_in_league_tab(self, url):
        self.main_nb.select(self.league_tab)
        self.id_var.set(url)
        self.load()

    # -- préparation (bouton, automatique ou revérification) ---------------------------------------------
    def mv_prepare(self, only=None):
        if self._batch is not None or not self.mv_key:
            return
        targets, missing = self._month_targets(self.cities.values(), self.mv_key)
        if only:
            targets = [t for t in targets if t[1]["id"] in only]
            missing = [c for c in missing if f"ville-{c['id']}" in only]
        try:
            pause = to_int(load_config().get("pause_auto_minutes", 2), 0, 30)
        except (ConfigError, ValueError):
            pause = 2
        self._run_month(self.mv_key, targets, missing, 0 if only else pause * 60, self.maps_var.get())

    def mv_stop(self):
        if self._batch is not None:
            self._batch["stop"].set()
            self.mv_info_var.set("Arrêt demandé : la ville en cours se termine…")

    def _run_month(self, key, targets, missing, pause_s, with_maps, mode=None, before=()):
        """Prépare les villes d'un mois, une après l'autre (mode : None = bouton, "auto", "recheck")."""
        label = month_label(key)
        state = {"key": key, "label": label, "stop": threading.Event(), "running": True, "mode": mode,
                 "before": set(before), "target_ids": [lg["id"] for _, lg in targets],
                 "missing_ids": [f"ville-{c['id']}" for c in missing]}
        self._batch = state
        status = self.mv_status.setdefault(label, {})
        issues = self.mv_issues.setdefault(label, {})
        results = self.mv_results.setdefault(label, {})
        for _, lg in targets:
            status[lg["id"]] = "En attente"
            issues.pop(lg["id"], None)
            results.pop(lg["id"], None)
        for city in missing:
            issues[f"ville-{city['id']}"] = {
                "city": city["name"], "url": region_url(city["id"]), "short": "ligue du mois pas créée",
                "issues": [f"la ligue de {month_title_fr(key)} n'est pas encore créée sur le site"]}
        if mode != "recheck" and key != self.mv_key:
            self.mv_key = key
            self._mv_fill_months()
        elif label == self.mv_label():
            self._mv_refresh_all()
        if mode != "recheck":
            self.main_nb.select(self.month_tab)
        self.mv_prepare_btn.configure(state="disabled")
        self.mv_stop_btn.configure(state="normal")
        self.mv_recheck_btn.configure(state="disabled")
        self.mv_progress.configure(maximum=max(1, len(targets)), value=0)
        self.busy(True)
        try:
            cfg = load_config()
        except ConfigError:
            cfg = copy.deepcopy(DEFAULT_CONFIG)
        stop = state["stop"]
        today = datetime.now().strftime("%Y-%m-%d")

        def info(msg):
            self._ui(self._mv_info, state, msg)

        def not_started(lg):
            return lg.get("status") in (STATUS_FR["pending"], "pending")

        def worker():
            try:
                run()
            except Exception as e:  # erreur imprévue : l'écran ne reste jamais bloqué sur « en cours »
                self._ui(self._mv_crash, state, f"Erreur inattendue : {e!r}")

        def run():
            done_results, done = [], 0
            for i, (city, lg) in enumerate(targets):
                if stop.is_set():
                    break
                if not_started(lg):
                    if (lg.get("end") or lg.get("start") or "9999") < today:  # date passée, rien d'entré
                        self._ui(self._mv_set, state, lg["id"], None, "", {
                            "city": city["name"], "url": league_url(lg), "short": "résultats pas entrés",
                            "issues": [f"la ligue est passée mais elle est encore « {STATUS_FR['pending']} » sur "
                                       "le site : les résultats ne sont pas entrés"]})
                    else:
                        self._ui(self._mv_set, state, lg["id"], None, "Pas encore jouée")
                    continue
                self._ui(self._mv_set, state, lg["id"], None, "Chargement…")
                try:
                    res = prepare_city_pages(city, lg, cfg, with_maps,
                                             lambda msg, i=i: info(f"({i + 1}/{len(targets)}) {msg}"))
                except ApiError as e:
                    self._ui(self._mv_set, state, lg["id"], None, f"Erreur : {e}")
                    if e.status == "paused":  # site EVA surchargé : on arrête tout
                        info(str(e))
                        break
                    continue
                except Exception as e:
                    self._ui(self._mv_set, state, lg["id"], None, f"Erreur inattendue : {e!r}")
                    continue
                done += 1
                res["issues"] = data_issues(lg, res["model"], with_maps, today)
                done_results.append((lg["id"], res))
                self._ui(self._mv_set, state, lg["id"], res, "")
                rest = [t for t in targets[i + 1:] if not not_started(t[1])]
                if rest and pause_s:
                    end = time.monotonic() + pause_s
                    while not stop.is_set():
                        left = end - time.monotonic()
                        if left <= 0:
                            break
                        info(f"{done} ville(s) prête(s). Pause : ville suivante dans "
                             f"{int(left) // 60}:{int(left) % 60:02d}…")
                        stop.wait(min(1.0, left))
            missing_teams, error, mappings, hnotes = None, None, {}, []
            results = [res for _, res in done_results]
            if results and not stop.is_set():
                # même nom dans plusieurs villes : « Nom (Ville) », gardé dans les réglages pour les mois suivants
                info("Recherche des équipes qui ont le même nom dans plusieurs villes…")
                try:
                    mappings, hnotes = resolve_homonyms(results, cfg, progress=info)
                except LiquipediaError as e:
                    hnotes = [f"Recherche des homonymes impossible : {e}"]
                if mappings:
                    try:
                        save_city_team_mappings(mappings)
                    except (ConfigError, OSError) as e:
                        hnotes.append(f"Noms pas enregistrés dans les réglages : {e}")
                    per_city = cfg.setdefault("equipes_par_ville", {})
                    for region, teams in mappings.items():
                        cur = per_city.get(region) if isinstance(per_city.get(region), dict) else {}
                        cur.update(teams)
                        per_city[region] = cur
                    for iid, res in done_results:
                        if res["region"] in mappings:
                            regenerate_city_pages(res, cfg)
                            res["renamed"] = mappings[res["region"]]
                            self._ui(self._mv_set, state, iid, res, "")
                missing_teams, error = self._check_liquipedia(results, cfg, info, hnotes)
            self._ui(self._mv_done, state, done, len(targets), missing_teams, error, mappings, hnotes)

        threading.Thread(target=worker, daemon=True).start()

    def _check_liquipedia(self, results, cfg, info, hnotes):
        """(dans un thread) Modèles d'équipe manquants et pages déjà publiées, en lecture seule."""
        missing_teams, error = None, None
        lp_names = sorted({n for res in results for n in res["teams"].values()}, key=str.lower)
        info("Recherche des équipes sans modèle sur Liquipedia…")
        try:
            found = check_teams_on_liquipedia(lp_names, cfg, info)
            missing_teams = [n for n in lp_names if found.get(n) is None]
        except LiquipediaError as e:
            error = str(e)
        info("Comparaison avec les pages déjà publiées sur Liquipedia…")
        try:
            current = lp_page_contents([t for res in results for t in (res["page"], res["rank_page"])], cfg, info)
            for res in results:
                res["current"] = {"page": current.get(res["page"]), "rank": current.get(res["rank_page"])}
                res["published"] = {"page": publish_status(res["current"]["page"], res["text"]),
                                    "rank": publish_status(res["current"]["rank"], res["rank_text"])}
        except LiquipediaError as e:
            hnotes.append(f"Comparaison avec les pages déjà publiées impossible : {e}")
        return missing_teams, error

    def mv_recheck_liquipedia(self):
        """Après avoir publié : revérifie les pages et les modèles sur Liquipedia (aucune requête au site EVA)."""
        label = self.mv_label()
        results = list(self.mv_results.get(label, {}).values())
        if not results or self._batch is not None:
            messagebox.showinfo("Mois", "Prépare d'abord le mois.") if not results else None
            return
        try:
            cfg = load_config()
        except ConfigError:
            cfg = copy.deepcopy(DEFAULT_CONFIG)
        state = {"key": self.mv_key, "label": label, "stop": threading.Event(), "running": True, "mode": "liquipedia",
                 "before": set(), "target_ids": [], "missing_ids": []}
        self._batch = state
        self.mv_prepare_btn.configure(state="disabled")
        self.mv_recheck_btn.configure(state="disabled")
        self.busy(True)

        def worker():
            try:
                hnotes = []
                missing_teams, error = self._check_liquipedia(results, cfg, lambda m: self._ui(self._mv_info, state, m),
                                                              hnotes)
                self._ui(self._mv_done, state, len(results), len(results), missing_teams, error, {}, hnotes)
            except Exception as e:
                self._ui(self._mv_crash, state, f"Erreur inattendue : {e!r}")

        threading.Thread(target=worker, daemon=True).start()

    # -- retours du thread (thread principal) --------------------------------------------------------------
    def _mv_info(self, state, msg):
        if state["label"] == self.mv_label() and state.get("mode") != "recheck":
            self.mv_info_var.set(msg)
        self.set_status(msg)

    def _mv_set(self, state, iid, res=None, status=None, issue=None):
        label = state["label"]
        if res:
            self.mv_results.setdefault(label, {})[iid] = res
            if res.get("issues"):
                self.mv_issues.setdefault(label, {})[iid] = {"city": res["city"], "url": res.get("url", ""),
                                                             "issues": res["issues"]}
            else:
                self.mv_issues.setdefault(label, {}).pop(iid, None)
        if issue:
            self.mv_issues.setdefault(label, {})[iid] = issue
        if status is not None:
            if status:
                self.mv_status.setdefault(label, {})[iid] = status
            else:
                self.mv_status.setdefault(label, {}).pop(iid, None)
        self._mv_refresh_row(label, iid)
        if self._mv_selected() == iid:
            self._mv_details()
        if state.get("target_ids"):
            st = self.mv_status.get(label, {})
            self.mv_progress.configure(value=sum(1 for t in state["target_ids"]
                                                 if st.get(t) not in ("En attente", "Chargement…")))

    def _mv_crash(self, state, msg):
        state["running"] = False
        self._batch = None
        self.busy(False)
        self.mv_prepare_btn.configure(state="normal")
        self.mv_stop_btn.configure(state="disabled")
        self.mv_info_var.set(msg)
        self.set_status(msg)

    def _mv_done(self, state, done, total, missing, error, mappings, hnotes):
        label = state["label"]
        state["running"] = False
        self._batch = None
        self.busy(False)
        self.mv_prepare_btn.configure(state="normal")
        self.mv_stop_btn.configure(state="disabled")
        stopped = state["stop"].is_set()
        status = self.mv_status.setdefault(label, {})
        for iid in state["target_ids"]:
            if status.get(iid) in ("En attente", "Chargement…"):
                status.pop(iid, None)  # arrêté avant cette ville : rien de changé
        if missing is not None:
            self.mv_missing[label] = missing
        results = list(self.mv_results.get(label, {}).values())
        if missing is not None or state["mode"] == "liquipedia":
            self.mv_templates[label] = templates_to_create(self.mv_missing.get(label) or [], results, mappings or {})
        self.mv_hnotes[label] = list(hnotes)
        self._mv_save_summary(label)
        if state["mode"] == "liquipedia":
            msg = "Liquipedia revérifié."
        else:
            msg = f"{month_title(state['key'])} : {done} ville(s) préparée(s) sur {total}."
        issues = self.mv_issues.get(label, {})
        if issues and state["mode"] != "liquipedia":
            msg += f" {len(issues)} ville(s) incomplète(s) : clic droit > « Copier le message au référent »."
        renamed = sum(len(v) for v in (mappings or {}).values())
        if renamed:
            msg += f" {renamed} équipe(s) au même nom qu'une autre ville : nom de la ville ajouté entre parenthèses."
        pubs = [st for res in results if res.get("published") for st in res["published"].values()]
        if pubs:
            msg += (f" Sur Liquipedia : {pubs.count(PUB_NEW)} page(s) à créer, {pubs.count(PUB_DIFF)} à mettre "
                    f"à jour, {pubs.count(PUB_SAME)} déjà à jour.")
        if missing:
            msg += f" {len(missing)} modèle(s) d'équipe à créer (« Modèles à créer… »)."
        elif error:
            msg += f" Vérification des équipes impossible : {error}"
        if stopped:
            msg = "Arrêté. " + msg
        if label == self.mv_label():
            self.mv_recheck_btn.configure(state="normal" if results else "disabled")
            self._mv_refresh_all()
            if state.get("mode") != "recheck":
                self.mv_info_var.set(msg)
        self.set_status(msg)
        if state.get("mode") in ("auto", "recheck") and not stopped:
            self._auto_month_done(state, msg)

    def _mv_save_summary(self, label):
        """Résumé de chaque ville du mois, gardé pour le prochain lancement (statuts seulement, pas les pages)."""
        summ = self.follow_state.setdefault("mois", {}).setdefault(label, {})
        iids = set(self.mv_results.get(label, {})) | set(self.mv_issues.get(label, {})) | set(
            self.mv_status.get(label, {}))
        for iid in iids:
            v = self._mv_view(label, iid)
            city = (v["res"] or {}).get("city") or (self.mv_issues.get(label, {}).get(iid) or {}).get("city") or \
                (summ.get(iid) or {}).get("ville") or (self.mv_rows.get(iid) or {}).get("city", {}).get("name", "")
            summ[iid] = {"ville": city, "page": v["page"], "rank_page": v["rank"],
                         "pub_page": v["pub"].get("page") or "", "pub_rank": v["pub"].get("rank") or "",
                         "missing": v["missing"], "issues": v["issues"], "short": v["short"],
                         "status": v["transient"] or "", "url": v["url"]}
        mois = self.follow_state["mois"]
        for old in sorted(mois)[:-6]:
            mois.pop(old, None)
        save_follow_state(self.follow_state)

    def _auto_month_done(self, state, msg):
        """Fin d'une préparation automatique ou d'une revérification : suivi, dossier, alerte."""
        label = state["label"]
        incomplete = sorted({iss["city"] for iss in self.mv_issues.get(label, {}).values()})
        auto = self.follow_state.setdefault("auto", auto_state({}))
        auto["incomplete"][label] = incomplete
        auto["incomplete"] = dict(list(auto["incomplete"].items())[-3:])
        auto["last_recheck"] = time.time()  # prochaine revérification des salles en retard : dans un jour
        save_follow_state(self.follow_state)
        if state["mode"] == "recheck":
            fixed = sorted(set(state["before"]) - set(incomplete))
            if not fixed:  # rien de nouveau : on ne dérange pas
                return
            msg = (f"{len(fixed)} salle(s) ont mis leurs infos à jour : {', '.join(title_case(n) for n in fixed)}. "
                   "Leurs pages sont prêtes.")
            if self.mv_key != state["key"]:
                self.mv_key = state["key"]
                self._mv_fill_months()
            self.mv_info_var.set(msg)
        else:
            try:
                folder = clean(load_config().get("dossier_pages"))
            except ConfigError:
                folder = ""
            results = list(self.mv_results.get(label, {}).values())
            if folder and results:
                dest = os.path.join(folder, safe_filename(label))
                try:
                    msg = f"Préparation automatique : {msg} {save_pages_to_folder(results, dest)} pages enregistrées dans {dest}."
                except OSError as e:
                    msg = f"Préparation automatique : {msg} Enregistrement dans le dossier impossible : {e}"
            else:
                msg = f"Préparation automatique : {msg}"
            self.mv_info_var.set(msg)
        self.set_status(msg)
        self.main_nb.select(self.month_tab)
        self.deiconify()
        self.lift()
        self.bell()
        flash_window(self)

    # -- modèles d'équipe à créer ------------------------------------------------------------------------
    def _show_templates(self, label, only_city=None):
        """Valeurs à remplir dans Special:TeamTemplate pour chaque équipe sans modèle."""
        templates = self.mv_templates.get(label) or []
        if only_city:
            res_teams = {n for iid, res in self.mv_results.get(label, {}).items() if res["city"] == only_city
                         for n in res["teams"].values()}
            templates = [t for t in templates if t["name"] in res_teams]
        if not templates and not self.mv_hnotes.get(label):
            if label not in self.mv_templates:
                messagebox.showinfo("Modèles", "Prépare d'abord le mois : le programme cherche alors les équipes "
                                               "sans modèle sur Liquipedia.")
            else:
                messagebox.showinfo("Modèles", "Toutes les équipes ont déjà un modèle sur Liquipedia.")
            return None
        win = tk.Toplevel(self)
        win.title("Modèles d'équipe à créer" + (f" – {title_case(only_city)}" if only_city else ""))
        win.geometry("1120x520")
        intro = ("Crée ces modèles avant de publier les pages. Pour chaque équipe : « Remplir sur Liquipedia ». "
                 "Avec le script Chrome, le formulaire se remplit tout seul ; sinon clique sur ton favori "
                 "« Remplir modèle EVA ». Vérifie, puis clique sur « Create templates ». Le nom court est une "
                 "proposition, change-le si l'équipe a un tag.")
        notes = "\n".join(f"• {n}" for n in self.mv_hnotes.get(label) or [])
        ttk.Label(win, text=intro + ("\n" + notes if notes else ""), wraplength=1080, justify="left",
                  padding=(10, 8)).pack(fill="x")
        cols = (("name", "Name", 240), ("template", "Template Name", 240), ("bracket", "Bracket Display Name", 180),
                ("short", "Short Name", 100), ("city", "Ville", 140))
        tree = ttk.Treeview(win, columns=[c[0] for c in cols], show="headings", selectmode="browse")
        for col, title, width in cols:
            tree.heading(col, text=title)
            tree.column(col, width=width, anchor="w")
        tree.pack(fill="both", expand=True, padx=10)
        rows = {}
        for i, t in enumerate(templates):
            rows[str(i)] = t
            tree.insert("", "end", iid=str(i), values=tuple(t[c[0]] for c in cols))
        if rows:
            tree.selection_set("0")
        info = tk.StringVar(value=f"{len(rows)} modèle(s) à créer.")
        ttk.Label(win, textvariable=info, padding=(10, 4)).pack(fill="x")

        def selected():
            sel = tree.selection()
            return rows[sel[0]] if sel else None

        def copy_field(field, name):
            t = selected()
            if t:
                self.clipboard_clear()
                self.clipboard_append(t[field])
                info.set(f"{name} copié : {t[field] or '(vide)'}")

        def copy_list():
            lines = [f"{t['name']} | template: {t['template']} | bracket: {t['bracket']} | short: {t['short']}"
                     for t in rows.values()]
            self.clipboard_clear()
            self.clipboard_append("\n".join(lines))
            info.set(f"Liste de {len(lines)} modèle(s) copiée.")

        def fill_form():
            t = selected()
            if not t:
                messagebox.showinfo("Modèles", "Choisis une équipe dans la liste.", parent=win)
                return
            info.set(self._fill_team_template(t))

        tree.bind("<Double-1>", lambda e: fill_form())
        bar0 = ttk.Frame(win, padding=(10, 6, 10, 0))
        bar0.pack(fill="x")
        ttk.Button(bar0, text="Remplir sur Liquipedia", command=fill_form).pack(side="left", padx=(0, 6))
        ttk.Button(bar0, text="Installer le favori (1 fois)", command=lambda: self._install_bookmarklet(win)).pack(
            side="left", padx=(0, 6))
        bar = ttk.Frame(win, padding=10)
        bar.pack(fill="x")
        for text, cmd in (("Copier Name", lambda: copy_field("name", "Name")),
                          ("Copier Template Name", lambda: copy_field("template", "Template Name")),
                          ("Copier Bracket Display Name", lambda: copy_field("bracket", "Bracket Display Name")),
                          ("Copier Short Name", lambda: copy_field("short", "Short Name")),
                          ("Copier la liste", copy_list),
                          ("Ouvrir Special:TeamTemplate",
                           lambda: open_url("https://liquipedia.net/eva/Special:TeamTemplate"))):
            ttk.Button(bar, text=text, command=cmd).pack(side="left", padx=(0, 6))
        ttk.Button(bar, text="Fermer", command=win.destroy).pack(side="right")
        return win

    # ======================================================================
    # Réglages (fenêtre), assistant de démarrage, mode d'emploi
    # ======================================================================
    def _table_editor(self, parent, columns, rows, help_text=""):
        """Petit tableau modifiable : sélectionne une ligne, change les cases en dessous, « Appliquer »."""
        frame = ttk.Frame(parent)
        if help_text:
            ttk.Label(frame, text=help_text, wraplength=820, justify="left", foreground="#555555").pack(
                fill="x", pady=(0, 6))
        wrap = ttk.Frame(frame)
        wrap.pack(fill="both", expand=True)
        tree = ttk.Treeview(wrap, columns=[str(i) for i in range(len(columns))], show="headings", height=10)
        for i, (title, width) in enumerate(columns):
            tree.heading(str(i), text=title, anchor="w")
            tree.column(str(i), width=width, anchor="w")
        ys = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=ys.set)
        ys.pack(side="right", fill="y")
        tree.pack(fill="both", expand=True)
        for r in rows:
            tree.insert("", "end", values=tuple(r))
        form = ttk.Frame(frame, padding=(0, 6, 0, 0))
        form.pack(fill="x")
        vars_, entries = [], []
        for i, (title, width) in enumerate(columns):
            ttk.Label(form, text=title).grid(row=0, column=i, sticky="w", padx=(0, 6))
            v = tk.StringVar()
            e = ttk.Entry(form, textvariable=v, width=max(12, width // 9))
            e.grid(row=1, column=i, sticky="we", padx=(0, 6))
            vars_.append(v)
            entries.append(e)
        frame.entries = entries

        filling = [False]

        def on_select(_e=None):
            sel = tree.selection()
            if sel:
                filling[0] = True
                try:
                    vals = list(tree.item(sel[0], "values")) + [""] * len(vars_)
                    for v, val in zip(vars_, vals):
                        v.set(val)
                finally:
                    filling[0] = False

        def values():
            return tuple(clean(v.get()) for v in vars_)

        def live(*_a):
            """Ce qui est tapé dans les cases change tout de suite la ligne choisie (pas de bouton à cliquer)."""
            sel = tree.selection()
            if sel and not filling[0]:
                tree.item(sel[0], values=values())

        def add():
            tree.selection_remove(tree.selection())
            item = tree.insert("", "end", values=tuple("" for _ in vars_))
            tree.selection_set(item)
            tree.see(item)
            frame.entries[0].focus_set()

        def delete():
            for item in tree.selection():
                tree.delete(item)
            filling[0] = True
            try:
                for v in vars_:
                    v.set("")
            finally:
                filling[0] = False

        for v in vars_:
            v.trace_add("write", live)
        tree.bind("<<TreeviewSelect>>", on_select)
        bar = ttk.Frame(frame, padding=(0, 6, 0, 0))
        bar.pack(fill="x")
        ttk.Label(bar, text="Choisis une ligne puis modifie les cases : c'est pris en compte tout de suite.",
                  foreground="#555555").pack(side="left")
        ttk.Button(bar, text="Supprimer la ligne", command=delete).pack(side="right")
        ttk.Button(bar, text="Ajouter une ligne", command=add).pack(side="right", padx=6)
        frame.get_rows = lambda: [r for r in (tuple(clean(x) for x in tree.item(i, "values"))
                                              for i in tree.get_children()) if any(r)]
        frame.tree, frame.vars, frame.add, frame.delete = tree, vars_, add, delete
        return frame

    def open_settings(self):
        """Fenêtre des réglages : plus besoin d'écrire le fichier JSON à la main."""
        try:
            cfg = load_config()
        except ConfigError as e:
            if messagebox.askyesno("Réglages", f"{e}\n\nOuvrir le fichier pour le corriger ?"):
                self.open_config()
            return None
        win = tk.Toplevel(self)
        win.title("Réglages")
        win.geometry("900x620")
        nb = ttk.Notebook(win)
        nb.pack(fill="both", expand=True, padx=10, pady=10)

        # Général
        g = ttk.Frame(nb, padding=12)
        nb.add(g, text="Général")
        v = {
            "preparation_automatique": tk.BooleanVar(value=cfg.get("preparation_automatique", True) is not False),
            "pause_auto_minutes": tk.StringVar(value=str(cfg.get("pause_auto_minutes", 2))),
            "dossier_pages": tk.StringVar(value=clean(cfg.get("dossier_pages"))),
            "heure_matchs": tk.StringVar(value=clean(cfg.get("heure_matchs"))),
            "heure_fin": tk.StringVar(value=clean(cfg.get("heure_fin"))),
            "contact_liquipedia": tk.StringVar(value=clean(cfg.get("contact_liquipedia"))),
            "liquipediatier": tk.StringVar(value=clean(cfg.get("liquipediatier"))),
            "liquipediatiertype": tk.StringVar(value=clean(cfg.get("liquipediatiertype"))),
            "drapeau_joueurs": tk.StringVar(value=clean(cfg.get("drapeau_joueurs"))),
        }
        ttk.Checkbutton(g, text="Préparer le mois tout seul quand ses ligues sont terminées",
                        variable=v["preparation_automatique"]).grid(row=0, column=0, columnspan=3, sticky="w")
        fields = [("pause_auto_minutes", "Pause entre deux villes (minutes)", "de 0 à 30"),
                  ("dossier_pages", "Dossier où enregistrer les pages", "vide = pas d'enregistrement automatique"),
                  ("heure_matchs", "Heure des matchs", "ex. 19:40 ; vide = heures du site"),
                  ("heure_fin", "Fin de soirée", "ex. 23:00"),
                  ("contact_liquipedia", "Ton pseudo Liquipedia", "envoyé à Liquipedia comme contact"),
                  ("liquipediatier", "Tier Liquipedia", "ex. 5"),
                  ("liquipediatiertype", "Type de tier", "ex. Monthly"),
                  ("drapeau_joueurs", "Drapeau des joueurs", "ex. fr ; vide = pays de la salle")]
        for r, (key, label, hint) in enumerate(fields, 1):
            ttk.Label(g, text=label).grid(row=r, column=0, sticky="w", pady=4)
            ttk.Entry(g, textvariable=v[key], width=44).grid(row=r, column=1, sticky="w", padx=8)
            ttk.Label(g, text=hint, foreground="#666666").grid(row=r, column=2, sticky="w")
        ttk.Button(g, text="Parcourir…", command=lambda: v["dossier_pages"].set(
            filedialog.askdirectory(parent=win) or v["dossier_pages"].get())).grid(row=2, column=3, sticky="w")

        # Villes
        names = merge_names(self.cities, *([k for k, x in (cfg.get(key) or {}).items() if x]
                                           for key in ("villes", "series", "referents")))
        city_rows = [(n, clean(lookup(cfg.get("villes"), n) or ""), clean(lookup(cfg.get("series"), n) or ""),
                      clean(lookup(cfg.get("referents"), n) or "")) for n in names]
        villes = self._table_editor(nb, [("Salle sur le site", 170), ("Ville sur Liquipedia", 170),
                                         ("Série (« Chti » → Chti League)", 210), ("Référent (Discord)", 170)],
                                    city_rows, "Nom de chaque salle tel qu'il est sur competitive.eva.gg (ex. LILLE). "
                                               "Les cases vides gardent le nom du site.")
        nb.add(villes, text="Villes")

        # Équipes
        team_rows = [(k, "", clean(val)) for k, val in (cfg.get("equipes") or {}).items() if isinstance(val, str) and val]
        for region, teams in (cfg.get("equipes_par_ville") or {}).items():
            if isinstance(teams, dict):
                team_rows += [(k, region, clean(val)) for k, val in teams.items() if isinstance(val, str)]
        equipes = self._table_editor(nb, [("Équipe sur le site", 220), ("Salle (vide = toutes)", 170),
                                          ("Nom du modèle Liquipedia", 260)], sorted(team_rows, key=lambda r: r[0].lower()),
                                     "Nom à utiliser sur Liquipedia quand il est différent du site. Avec une salle, "
                                     "le nom ne vaut que pour cette salle (équipes au même nom dans deux villes).")
        nb.add(equipes, text="Équipes")

        joueurs = self._table_editor(nb, [("Pseudo sur le site (avec ou sans tag)", 300), ("Nom Liquipedia", 260)],
                                     sorted(((k, clean(x)) for k, x in (cfg.get("joueurs") or {}).items()
                                             if isinstance(x, str) and x), key=lambda r: r[0].lower()))
        nb.add(joueurs, text="Joueurs")
        maps = self._table_editor(nb, [("Map sur le site (ex. cliff)", 300), ("Nom Liquipedia", 260)],
                                  sorted(((k, clean(x)) for k, x in (cfg.get("maps") or {}).items()
                                          if isinstance(x, str) and x), key=lambda r: r[0].lower()))
        nb.add(maps, text="Maps")

        # Points et splits
        p = ttk.Frame(nb, padding=12)
        nb.add(p, text="Points et splits")
        ttk.Label(p, text="Points par place, séparés par des virgules (ex. 100, 85, 70, 55)").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        point_vars = {}
        div_keys = sorted({str(k) for k in (cfg.get("points") or {})} | {"1", "2", "3", "4"}, key=lambda k: (len(k), k))
        for r, k in enumerate(div_keys, 1):
            ttk.Label(p, text=f"Division {k}").grid(row=r, column=0, sticky="w", pady=2)
            point_vars[k] = tk.StringVar(value=", ".join(str(x) for x in (cfg.get("points") or {}).get(k, [])))
            ttk.Entry(p, textvariable=point_vars[k], width=40).grid(row=r, column=1, sticky="w", padx=8)
        base = len(div_keys) + 2
        ttk.Label(p, text="Mois de chaque split, en anglais (ex. October, November, December)").grid(
            row=base, column=0, columnspan=2, sticky="w", pady=(12, 6))
        split_vars = {}
        for r, k in enumerate(sorted({str(k) for k in (cfg.get("mois_par_split") or {})} | {"1", "2", "3"}), base + 1):
            ttk.Label(p, text=f"Split {k}").grid(row=r, column=0, sticky="w", pady=2)
            split_vars[k] = tk.StringVar(value=", ".join((cfg.get("mois_par_split") or {}).get(k, [])))
            ttk.Entry(p, textvariable=split_vars[k], width=60).grid(row=r, column=1, sticky="w", padx=8)

        def collect():
            """Valeurs de la fenêtre -> réglages ; ConfigError si une case n'est pas valide."""
            out = {"preparation_automatique": bool(v["preparation_automatique"].get())}
            try:
                out["pause_auto_minutes"] = to_int(v["pause_auto_minutes"].get(), 0, 30)
            except ValueError:
                raise ConfigError("La pause doit être un nombre de minutes (de 0 à 30).")
            for key in ("heure_matchs", "heure_fin"):
                val = clean(v[key].get())
                if val and not re.fullmatch(r"\d{1,2}:\d{2}", val):
                    raise ConfigError(f"L'heure doit ressembler à 19:40 (« {val} »).")
                out[key] = val
            flag = clean(v["drapeau_joueurs"].get()).lower()
            if flag and not re.fullmatch(r"[a-z]{2,3}", flag):
                raise ConfigError("Le drapeau des joueurs doit faire 2 ou 3 lettres (ex. fr).")
            out["drapeau_joueurs"] = flag
            for key in ("dossier_pages", "contact_liquipedia", "liquipediatier", "liquipediatiertype"):
                out[key] = clean(v[key].get())[:300]
            out["villes"], out["series"], out["referents"] = {}, {}, {}
            for salle, ville, serie, referent in villes.get_rows():
                if salle:
                    for key, val in (("villes", ville), ("series", serie), ("referents", referent)):
                        if val:
                            out[key][salle[:200]] = val[:200]
            out["equipes"], out["equipes_par_ville"] = {}, {}
            for team, salle, lp in equipes.get_rows():
                if team and lp:
                    if salle:
                        out["equipes_par_ville"].setdefault(salle[:200], {})[team[:200]] = lp[:200]
                    else:
                        out["equipes"][team[:200]] = lp[:200]
            out["joueurs"] = {a[:200]: b[:200] for a, b in joueurs.get_rows() if a and b}
            out["maps"] = {a[:200]: b[:200] for a, b in maps.get_rows() if a and b}
            for key in ("villes", "series", "equipes", "joueurs", "maps"):
                for k in DEFAULT_CONFIG.get(key) or {}:  # valeur par défaut effacée : elle ne doit pas revenir
                    if lookup(out[key], k) is None:
                        out[key][k] = ""
            out["points"] = {}
            for k, var in point_vars.items():
                parts = [x for x in re.split(r"[,; ]+", var.get()) if x]
                try:
                    pts = [to_int(x, 0, 100000) for x in parts][:64]
                except ValueError:
                    raise ConfigError(f"Points de la division {k} : seulement des nombres séparés par des virgules.")
                if pts:
                    out["points"][k] = pts
            out["mois_par_split"] = {}
            for k, var in split_vars.items():
                months = []
                for x in [m for m in re.split(r"[,; ]+", var.get()) if m]:
                    n = month_from_name(x)
                    if not n:
                        raise ConfigError(f"Split {k} : « {x} » n'est pas un mois.")
                    months.append(MONTHS_EN[n - 1])
                if months:
                    out["mois_par_split"][k] = months
            return out

        def save():
            try:
                save_settings(collect(), replace_keys=("villes", "series", "referents", "equipes", "equipes_par_ville",
                                                       "joueurs", "maps", "points", "mois_par_split"))
            except (ConfigError, OSError) as e:
                messagebox.showerror("Réglages", str(e), parent=win)
                return
            win.destroy()
            self.auto_var.set(load_config().get("preparation_automatique", True) is not False)
            if self.model:
                self.fill_wiki()
            self.set_status("Réglages enregistrés.")

        bar = ttk.Frame(win, padding=(10, 0, 10, 10))
        bar.pack(fill="x")
        ttk.Button(bar, text="Enregistrer", command=save).pack(side="right")
        ttk.Button(bar, text="Annuler", command=win.destroy).pack(side="right", padx=6)
        ttk.Button(bar, text="Ouvrir le fichier (avancé)", command=self.open_config).pack(side="left")
        win.collect, win.save, win.tables = collect, save, {"villes": villes, "equipes": equipes}
        return win

    def open_assistant(self):
        """Assistant du premier lancement : script Chrome, référents, préparation automatique."""
        try:
            cfg = load_config()
        except ConfigError:
            cfg = copy.deepcopy(DEFAULT_CONFIG)
        win = tk.Toplevel(self)
        win.title("Bienvenue dans EVA Ligue Locale")
        win.geometry("760x520")
        body = ttk.Frame(win, padding=16)
        body.pack(fill="both", expand=True)
        pages = []

        p1 = ttk.Frame(body)
        ttk.Label(p1, text="1/3 – Le script Chrome", font=(self.f_base, self.f_size + 4, "bold")).pack(anchor="w")
        ttk.Label(p1, wraplength=700, justify="left", padding=(0, 10), text=(
            "Le programme prépare les pages Liquipedia des ligues locales. Avec le script Chrome (extension "
            "Tampermonkey), le code se colle tout seul quand le programme ouvre une page Liquipedia, et le formulaire "
            "des modèles d'équipe se remplit tout seul. Le script ne publie jamais rien : c'est toi qui cliques sur "
            "« Save ».\n\nSi tu ne veux pas installer d'extension, tu peux passer cette étape : tu colleras le code "
            "avec Ctrl+V.")).pack(anchor="w")
        ttk.Button(p1, text="Copier le script et voir comment l'installer",
                   command=lambda: self._install_userscript(win)).pack(anchor="w")
        pages.append(p1)

        p2 = ttk.Frame(body)
        ttk.Label(p2, text="2/3 – Les référents des salles", font=(self.f_base, self.f_size + 4, "bold")).pack(anchor="w")
        names = merge_names(self.cities, cfg.get("referents"))
        refs = self._table_editor(p2, [("Salle sur le site", 220), ("Référent (pseudo Discord, ex. @Pseudo)", 320)],
                                  [(n, clean(lookup(cfg.get("referents"), n) or "")) for n in names],
                                  "Quand une salle n'a pas mis ses infos à jour, le programme prépare un message pour son "
                                  "référent. Indique ici le pseudo de chaque référent (tu peux le faire plus tard dans "
                                  "Fichier > Réglages).")
        refs.pack(fill="both", expand=True, pady=(8, 0))
        pages.append(p2)

        p3 = ttk.Frame(body)
        ttk.Label(p3, text="3/3 – Préparation automatique", font=(self.f_base, self.f_size + 4, "bold")).pack(anchor="w")
        auto = tk.BooleanVar(value=cfg.get("preparation_automatique", True) is not False)
        folder = tk.StringVar(value=clean(cfg.get("dossier_pages")))
        ttk.Label(p3, wraplength=700, justify="left", padding=(0, 10), text=(
            "Si le programme reste ouvert, il prépare tout seul le mois quand ses ligues sont terminées (jamais au "
            "lancement), puis il clignote dans la barre des tâches. Il peut aussi enregistrer les pages dans un "
            "dossier.")).pack(anchor="w")
        ttk.Checkbutton(p3, text="Préparer le mois tout seul", variable=auto).pack(anchor="w")
        row = ttk.Frame(p3, padding=(0, 10))
        row.pack(fill="x")
        ttk.Label(row, text="Dossier des pages (facultatif) :").pack(side="left")
        ttk.Entry(row, textvariable=folder, width=50).pack(side="left", padx=6)
        ttk.Button(row, text="Parcourir…", command=lambda: folder.set(
            filedialog.askdirectory(parent=win) or folder.get())).pack(side="left")
        pages.append(p3)

        nav = ttk.Frame(win, padding=(16, 0, 16, 16))
        nav.pack(fill="x")
        step = {"i": 0}
        back_btn = ttk.Button(nav, text="Retour")
        next_btn = ttk.Button(nav, text="Suivant")

        def show(i):
            step["i"] = i
            for k, pg in enumerate(pages):
                if k == i:
                    pg.pack(fill="both", expand=True)
                else:
                    pg.pack_forget()
            back_btn.configure(state="normal" if i else "disabled")
            next_btn.configure(text="Terminer" if i == len(pages) - 1 else "Suivant")

        def finish():
            referents = dict(cfg.get("referents") or {})
            for salle, ref in refs.get_rows():
                if salle:
                    drop_key(referents, salle)
                    if ref:
                        referents[salle[:200]] = ref[:200]
            try:
                save_settings({"referents": referents, "preparation_automatique": bool(auto.get()),
                               "dossier_pages": clean(folder.get())[:300], "assistant_fait": True},
                              replace_keys=("referents",))
            except (ConfigError, OSError) as e:
                messagebox.showerror("Assistant", str(e), parent=win)
                return
            self.auto_var.set(bool(auto.get()))
            win.destroy()
            self.set_status("C'est prêt : choisis un mois et clique sur « Préparer le mois ».")

        def go_next():
            if step["i"] == len(pages) - 1:
                finish()
            else:
                show(step["i"] + 1)

        def skip():
            try:
                save_setting("assistant_fait", True)
            except (ConfigError, OSError):
                pass
            win.destroy()

        back_btn.configure(command=lambda: show(step["i"] - 1))
        next_btn.configure(command=go_next)
        next_btn.pack(side="right")
        back_btn.pack(side="right", padx=6)
        ttk.Button(nav, text="Passer", command=skip).pack(side="left")
        win.protocol("WM_DELETE_WINDOW", skip)
        show(0)
        win.next_btn, win.finish, win.refs = next_btn, finish, refs
        return win

    def open_readme(self):
        path = os.path.join(app_dir(), "LISEZMOI.txt")
        if not os.path.isfile(path):
            messagebox.showinfo("Mode d'emploi", "Le fichier LISEZMOI.txt n'est pas à côté du programme.")
            return
        try:
            open_text_file(path)
        except OSError:
            messagebox.showinfo("Mode d'emploi", f"Ouvre ce fichier : {path}")

    def check_teams(self):
        if not self.model:
            messagebox.showinfo("Équipes", "Charge d'abord une ligue.")
            return
        if self._checking_teams:
            return
        self._checking_teams = True
        self.check_teams_btn.configure(state="disabled")
        names, cfg = self.page_team_names()
        page_prefix = (self.wiki_page or "").rsplit("/", 1)[0] if self.wiki_page and "/" in self.wiki_page else ""
        progress = lambda msg: self._ui(self.set_status, msg)

        def worker():
            try:
                found = check_teams_on_liquipedia(list(names.values()), cfg, progress)
                missing = [(site, used) for site, used in names.items() if found.get(used) is None]
                suggestions, candidates = {}, []
                if missing and page_prefix:
                    try:
                        candidates = known_team_names(page_prefix, cfg, progress)
                    except LiquipediaError:
                        candidates = []
                for i, (site, used) in enumerate(missing[:15], 1):  # 15 recherches max (2 s chacune)
                    progress(f"Recherche d'équipes au nom proche sur Liquipedia ({i}/{min(len(missing), 15)})…")
                    try:
                        suggestions[site] = suggest_liquipedia_teams(used, cfg, progress, candidates)
                    except LiquipediaError:
                        suggestions[site] = []
            except LiquipediaError as e:
                self._ui(self._teams_done, None, None, None, str(e))
            except Exception as e:
                self._ui(self._teams_done, None, None, None, f"Erreur inattendue : {e!r}")
            else:
                self._ui(self._teams_done, names, missing, suggestions, None)

        threading.Thread(target=worker, daemon=True).start()

    def _teams_done(self, names, missing, suggestions, error):
        self._checking_teams = False
        self.check_teams_btn.configure(state="normal")
        if error:
            self.set_status(error)
            messagebox.showerror("Équipes", error)
            return
        if not missing:
            self.set_status(f"Les {len(names)} équipes ont un modèle sur Liquipedia.")
            messagebox.showinfo("Équipes", f"Les {len(names)} équipes ont un modèle sur Liquipedia.")
            return
        self.set_status(f"{len(missing)} équipe(s) sans modèle sur Liquipedia.")
        self.show_missing_teams(missing, suggestions, len(names))

    def show_missing_teams(self, missing, suggestions, total):
        win = tk.Toplevel(self)
        win.title("Équipes sans modèle sur Liquipedia")
        win.transient(self)
        win.geometry("900x440")
        ttk.Label(win, padding=(12, 12, 12, 4), wraplength=860, justify="left",
                  text=(f"{len(missing)} équipe(s) sur {total} n'ont pas de modèle sur Liquipedia : "
                        "{{TeamOpponent}} afficherait une erreur. Si le modèle existe sous un autre nom, tape ce nom "
                        "(ou garde la suggestion) et enregistre. Sinon, « Créer le modèle ».")).pack(anchor="w")
        outer = ttk.Frame(win, padding=(12, 4))
        outer.pack(fill="both", expand=True)
        canvas = tk.Canvas(outer, highlightthickness=0)
        sb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        grid = ttk.Frame(canvas)
        grid.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=grid, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        for col, label in enumerate(("Équipe sur le site", "Nom sur Liquipedia", "Suggestions", "")):
            ttk.Label(grid, text=label, font=(self.f_base, self.f_size, "bold")).grid(row=0, column=col, sticky="w", padx=4, pady=2)
        entries = {}
        for row, (site, used) in enumerate(missing, 1):
            ttk.Label(grid, text=site).grid(row=row, column=0, sticky="w", padx=4, pady=2)
            sugg = suggestions.get(site) or []
            var = tk.StringVar(value=sugg[0] if sugg else "")
            entries[site] = var
            ttk.Entry(grid, textvariable=var, width=30).grid(row=row, column=1, sticky="w", padx=4, pady=2)
            ttk.Label(grid, text=", ".join(sugg) or "—", foreground="#555555").grid(row=row, column=2, sticky="w", padx=4)
            ttk.Button(grid, text="Créer le modèle",
                       command=lambda v=var, u=used: self._fill_team_template(template_values(clean(v.get()) or u))
                       ).grid(row=row, column=3, sticky="w", padx=4, pady=2)

        def save():
            mappings = {site: var.get() for site, var in entries.items() if clean(var.get())}
            if not mappings:
                win.destroy()
                return
            try:
                save_team_mappings(mappings)
            except (ConfigError, OSError) as e:
                messagebox.showerror("Réglages", str(e))
                return
            win.destroy()
            self.fill_wiki()
            self.set_status(f"{len(mappings)} nom(s) d'équipe ajouté(s) aux réglages ; page regénérée.")

        bar = ttk.Frame(win, padding=12)
        bar.pack(fill="x")
        ttk.Button(bar, text="Installer le favori (1 fois)", command=lambda: self._install_bookmarklet(win)).pack(side="left")
        ttk.Button(bar, text="Enregistrer les noms", command=save).pack(side="right")
        ttk.Button(bar, text="Fermer", command=win.destroy).pack(side="right", padx=6)
        self._teams_win = win

    # -- Notabilité -----------------------------------------------------------
    def notability(self):
        self._city_leagues(self._choose_notability_season)

    def _choose_notability_season(self, city, leagues):
        self.loading = False
        self.busy(False)
        self.load_btn.configure(state="normal")
        seasons = list(dict.fromkeys(lg["season"] for lg in leagues if lg.get("season")))
        win = tk.Toplevel(self)
        win.title(f"Notabilité – {city['name']}")
        win.transient(self)
        ttk.Label(win, padding=(12, 12, 12, 6), text=f"Saison à analyser pour {city['name']} :").pack(anchor="w")
        choices = (seasons or []) + ["Toutes les saisons"]
        var = tk.StringVar(value=choices[0])
        ttk.Combobox(win, textvariable=var, values=choices, state="readonly", width=28).pack(padx=12, anchor="w")

        def go():
            choice = var.get()
            chosen = [lg for lg in leagues if choice == "Toutes les saisons" or lg.get("season") == choice]
            win.destroy()
            self._run_notability(city, chosen, choice)

        bar = ttk.Frame(win, padding=12)
        bar.pack(fill="x")
        ttk.Button(bar, text="Analyser", command=go).pack(side="right")
        ttk.Button(bar, text="Annuler", command=win.destroy).pack(side="right", padx=6)

    def _run_notability(self, city, leagues, season):
        if not leagues or self.loading:
            return
        try:
            cfg = load_config()
        except ConfigError:
            cfg = copy.deepcopy(DEFAULT_CONFIG)
        self.loading = True
        self.busy(True)
        self.load_btn.configure(state="disabled")
        progress = lambda msg: self._ui(self.set_status, msg)

        def worker():
            try:
                rows = season_players(city["id"], leagues[:24], cfg, progress, leagues[0].get("source", DEFAULT_SOURCE))
            except ApiError as e:
                self._ui(self.on_error, str(e))
            except Exception as e:
                self._ui(self.on_error, f"Erreur inattendue : {e!r}")
            else:
                self._ui(self.show_notability, city, season, len(leagues), rows)

        threading.Thread(target=worker, daemon=True).start()

    def show_notability(self, city, season, n_leagues, rows):
        self.loading = False
        self.busy(False)
        self.load_btn.configure(state="normal")
        self.set_status(f"Notabilité : {len(rows)} joueurs sur {n_leagues} ligue(s) de {city['name']} ({season}).")
        win = tk.Toplevel(self)
        win.title(f"Notabilité – {city['name']} – {season}")
        win.geometry("1100x560")
        ttk.Label(win, padding=(12, 10, 12, 4),
                  text=(f"{len(rows)} joueurs, {n_leagues} ligue(s). Points LL = points du Prize Pool Liquipedia "
                        "(réglage « points »). Tags d'équipe retirés des pseudos. Double-clic sur un joueur = "
                        "copier ses résultats pour NotabiliteEVA.")).pack(anchor="w")
        frame = ttk.Frame(win, padding=(12, 0))
        frame.pack(fill="both", expand=True)
        cols = [key for key, _ in NOTABILITY_COLUMNS]
        tree = ttk.Treeview(frame, columns=cols, show="headings")
        widths = {"player": 150, "teams": 190, "leagues": 115, "best_division": 145, "best_place": 125,
                  "wins": 95, "points": 85, "detail": 420}
        for key, label in NOTABILITY_COLUMNS:
            tree.heading(key, text=label)
            tree.column(key, width=widths[key], anchor="w" if key in ("player", "teams", "detail") else "center",
                        stretch=key == "detail")
        ys = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        xs = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        ys.pack(side="right", fill="y")
        xs.pack(side="bottom", fill="x")
        tree.pack(fill="both", expand=True)
        for i, r in enumerate(rows):
            tree.insert("", "end", iid=str(i), values=[
                r["player"], r["teams"], r["leagues"], r["best_division"] or "—",
                ordinal_fr(r["best_place"]) if r["best_place"] else "—", r["wins"], fmt_num(r["points"]), r["detail"]])

        def export():
            name = safe_filename(f"notabilite {city['name']} {season}")
            path = filedialog.asksaveasfilename(parent=win, defaultextension=".csv", initialfile=f"{name}.csv",
                                                filetypes=[("CSV (Excel)", "*.csv")])
            if path:
                try:
                    with open(path, "w", encoding="utf-8-sig", newline="") as f:
                        f.write(notability_csv(rows))
                except OSError as e:
                    messagebox.showerror("Export", str(e), parent=win)
                    return
                self.set_status(f"Exporté : {path}")

        def copy_all():
            self.clipboard_clear()
            self.clipboard_append(notability_csv(rows, delimiter="\t"))
            self.set_status("Tableau copié (collable dans Excel ou Google Sheets).")

        def copy_for_calculator(event=None):
            sel = tree.selection()
            if not sel:
                messagebox.showinfo("Calculateur", "Choisis d'abord un joueur dans la liste.", parent=win)
                return
            row = rows[int(sel[0])]
            if not row.get("calc"):
                messagebox.showinfo("Calculateur", f"Aucun résultat classé pour {row['player']}.", parent=win)
                return
            self.clipboard_clear()
            self.clipboard_append(calculator_text(row))
            self.set_status(f"{row['player']} : {len(row['calc'])} tournoi(s) copié(s). Dans NotabiliteEVA, "
                            "fais Ctrl+V sur la page (pas dans une case).")

        tree.bind("<Double-Button-1>", copy_for_calculator)

        bar = ttk.Frame(win, padding=12)
        bar.pack(fill="x")
        ttk.Button(bar, text="Exporter (.csv)", command=export).pack(side="right")
        ttk.Button(bar, text="Copier le tableau", command=copy_all).pack(side="right", padx=6)
        ttk.Button(bar, text="Copier pour le calculateur", command=copy_for_calculator).pack(side="right")
        ttk.Button(bar, text="Fermer", command=win.destroy).pack(side="left")
        self._notability_win = win

    def copy_wiki(self):
        if not self.wiki_text:
            return
        self.clipboard_clear()
        self.clipboard_append(self.wiki_text)
        self.set_status("Code Liquipedia copié : colle-le dans la page d'édition.")

    def compare_wiki(self):
        """Compare la page préparée avec celle qui est publiée sur Liquipedia (lecture seule)."""
        if not self.wiki_page or not self.wiki_text:
            messagebox.showinfo("Comparer", "Charge d'abord une ligue.")
            return
        page, text = self.wiki_page, self.wiki_text
        try:
            cfg = load_config()
        except ConfigError:
            cfg = copy.deepcopy(DEFAULT_CONFIG)
        self.busy(True)
        self.set_status(f"Lecture de {page} sur Liquipedia…")

        def worker():
            try:
                current = lp_page_contents([page], cfg).get(page)
            except LiquipediaError as e:
                self._ui(self._compare_done, page, text, None, str(e))
            except Exception as e:
                self._ui(self._compare_done, page, text, None, f"Erreur inattendue : {e!r}")
            else:
                self._ui(self._compare_done, page, text, current, None)

        threading.Thread(target=worker, daemon=True).start()

    def _compare_done(self, page, text, current, error):
        self.busy(False)
        if error:
            self.set_status(error)
            messagebox.showerror("Comparer", error)
            return
        self.set_status(f"{page} : {publish_status(current, text)} sur Liquipedia.")
        self._show_diff(self, page, [("Page", page, current, text)])

    def open_wiki_edit(self):
        if self.wiki_page:
            if self.wiki_text:  # le code est déjà copié : il reste à le coller (Ctrl+V)
                self.clipboard_clear()
                self.clipboard_append(self.wiki_text)
                self.set_status("Code copié : avec le script Chrome il se colle tout seul ; sinon clique dans la "
                                "zone de texte de Liquipedia, Ctrl+V, puis « Show preview ».")
            open_url(LIQUIPEDIA_EDIT_URL.format(page=urllib.parse.quote(self.wiki_page)))

    def regen_wiki(self):
        if self.fill_wiki():
            self.set_status("Page Liquipedia regénérée avec les réglages actuels.")

    def open_config(self):
        try:
            load_config()  # crée le fichier s'il n'existe pas encore
        except ConfigError:
            pass
        try:
            open_text_file(CONFIG_PATH)
        except OSError:
            messagebox.showinfo("Réglages", f"Ouvre ce fichier avec le Bloc-notes :\n{CONFIG_PATH}")

    def open_page(self):
        if self.model:
            open_url(self.model["info"]["url"])

    def copy_text(self):
        if not self.model:
            return
        self.clipboard_clear()
        self.clipboard_append(text_summary(self.model))
        self.set_status("Résumé copié dans le presse-papiers.")

    def save_text(self):
        if not self.model:
            return
        name = safe_filename(self.model["info"]["name"])
        path = filedialog.asksaveasfilename(defaultextension=".txt", initialfile=f"{name}.txt",
                                            filetypes=[("Texte", "*.txt")])
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text_summary(self.model))
            self.set_status(f"Enregistré : {path}")


_instance_mutex = None


def program_fingerprint():
    """Empreinte SHA-256 du fichier du programme (ou du .exe), au format de Get-FileHash."""
    path = sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__)
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return "illisible"
    return h.hexdigest().upper()  # même format que Get-FileHash (PowerShell)


def already_running():
    """Windows : True si le programme est déjà ouvert (deux programmes ouverts = deux fois plus de requêtes
    sur le site EVA et deux préparations automatiques en même temps)."""
    global _instance_mutex
    if not sys.platform.startswith("win"):
        return False
    try:
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        _instance_mutex = kernel32.CreateMutexW(None, False, "Local\\EVALigueLocale")
        return bool(_instance_mutex) and ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return False


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:  # texte net sur les écrans haute résolution (Windows)
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    if already_running():
        root = tk.Tk()
        root.withdraw()
        messagebox.showinfo(APP_NAME, "EVA Ligue Locale est déjà ouvert : regarde dans la barre des tâches.")
        root.destroy()
        return
    migrate_old_files()
    app = App()
    if "--reduit" in argv:  # lancé avec Windows : réduit dans la barre des tâches
        app.iconify()
    app.mainloop()


if __name__ == "__main__":
    main()
