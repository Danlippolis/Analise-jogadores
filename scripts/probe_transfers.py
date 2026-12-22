"""Sonda o /transfers da API-Football: quanto das transferências traz valor pago? Só lê; imprime um resumo.

    python scripts/probe_transfers.py 71 72 39 140
"""
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from moneyball import db  # noqa: E402
from moneyball.api_football import ApiFootball  # noqa: E402

FEE = re.compile(r"[€$£]\s*[\d.,]+\s*[MK]?", re.I)


def kind(t: str | None) -> str:
    t = (t or "").strip()
    if not t or t.upper() == "N/A":
        return "sem info"
    if FEE.search(t):
        return "valor"
    low = t.lower()
    if "loan" in low or "empr" in low:
        return "empréstimo"
    if "free" in low:
        return "livre"
    return "outro: " + t[:20]


with db.connect(os.environ["DATABASE_URL"]) as conn, ApiFootball(os.environ["APIFOOTBALL_KEY"], min_interval=0.5, max_requests=120) as api:
    for league in sys.argv[1:]:
        teams = [r[0] for r in conn.execute(
            """SELECT DISTINCT x.external_id FROM core.fixture f
               JOIN core.external_id xc ON xc.entity = 'competition' AND xc.internal_id = f.competition_id
               JOIN core.external_id x ON x.entity = 'team' AND x.internal_id = f.home_team_id
               WHERE xc.external_id = %s AND f.season = 2025""", (league,))]
        c, recent, examples = Counter(), Counter(), []
        for t in teams[:20]:
            for item in api.get("transfers", team=t).get("response", []):
                for tr in item.get("transfers", []):
                    if (tr.get("teams") or {}).get("in", {}).get("id") != int(t):
                        continue
                    k = kind(tr.get("type"))
                    c[k] += 1
                    if (tr.get("date") or "") >= "2022-01-01":
                        recent[k] += 1
                        if k == "valor" and len(examples) < 5:
                            examples.append(f'{item["player"]["name"]}: {tr["type"]} ({tr["date"]})')
        print(f"liga {league}: {len(teams)} times; chegadas desde 2022: {dict(recent)}; todas: {dict(c)}")
        print("   exemplos:", examples)
