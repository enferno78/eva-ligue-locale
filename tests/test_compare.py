"""Comparaison avec les pages déjà publiées sur Liquipedia."""
import os, sys, tempfile
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()  # réglages de test isolés
sys.path.insert(0, sys.argv[1])
import eva_ligue_locale as E

asked = []


def fake_lp(params, kind, cfg=None, post=False, progress=None):
    # même forme que la vraie réponse de l'API Liquipedia (formatversion=2), vérifiée sur liquipedia.net/eva
    asked.append((kind, params["titles"]))
    titles = params["titles"].split("|")
    return {"batchcomplete": True, "query": {
        "normalized": [{"fromencoded": False, "from": t, "to": t.replace("_", " ")} for t in titles if "_" in t],
        "pages": [{"title": t.replace("_", " "), "missing": True} if "Nowhere" in t else
                  {"title": t.replace("_", " "), "revisions": [{"slots": {"main": {"content": f"texte de {t}"}}}]}
                  for t in titles]}}


E.lp_request = fake_lp
titles = [f"League_Local/2026/City{i}/November" for i in range(60)] + ["League_Local/2026/Nowhere/December"]
out = E.lp_page_contents(titles)
assert len(asked) == 2 and all(k == "query" for k, _ in asked)          # 50 pages par requête
assert out["League_Local/2026/City3/November"] == "texte de League_Local/2026/City3/November"
assert out["League_Local/2026/Nowhere/December"] is None and len(out) == 61

S, N, D = E.PUB_SAME, E.PUB_NEW, E.PUB_DIFF
assert E.publish_status(None, "x") == N
assert E.publish_status("a  \r\nb\n\n\n\nc\n", "a\nb\n\nc") == S        # espaces et lignes vides ignorés
assert E.publish_status("a\nb", "a\nc") == D
d = E.wikitext_diff("a\nb\nc", "a\nB\nc")
assert "-b" in d and "+B" in d and "--- Liquipedia" in d and "+++ EVA Ligue Locale" in d
big = E.wikitext_diff("\n".join(f"a{i}" for i in range(2000)), "\n".join(f"b{i}" for i in range(2000)), max_lines=50)
assert big.count("\n") == 50 and "lignes de plus" in big
print("OK compare")
