"""Sonda se as APIs trazem erros que levaram a gol ou finalização, por jogador. Só lê; imprime um resumo.

    python scripts/probe_errors.py [partidas por liga]
"""
import os
import re
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from moneyball.api_football import ApiFootball  # noqa: E402
from moneyball.pitchapi import PitchApi, PitchError  # noqa: E402

LEAGUES = {"Série A": "l_1D8Xrl", "Série B": "l_3qUkB8", "Premier League": "l_4WFCIZ", "La Liga": "l_0ErfuF",
           "Serie A (ITA)": "l_0ALvwF", "Ligue 1": "l_3FJFUl"}
HIT = re.compile(r"error|mistake|led_to|own_goal|conceded|last_man|clearance_off|dribbled_past|dispossess", re.I)
N = int(sys.argv[1]) if len(sys.argv) > 1 else 20


def paths(x, pre=""):
    if isinstance(x, dict):
        for k, v in x.items():
            yield from paths(v, f"{pre}.{k}" if pre else k)
    elif isinstance(x, list):
        for v in x[:1]:
            yield from paths(v, pre + "[]")
    else:
        yield pre


def entries(stats):
    """[(grupo, chave, valor)] nos dois formatos: lista de grupos (SDK) ou dicionário (OpenAPI)."""
    for g in stats if isinstance(stats, list) else [stats or {}]:
        for label, e in (g.get("stats") or {}).items():
            st = (e or {}).get("stat") or {}
            yield g.get("key"), e.get("key") or label, st.get("value")


with PitchApi(os.environ["PITCHAPI_KEY"], max_requests=6 * (N + 1) + 5) as api:
    keys, sample = defaultdict(set), []
    for name, lid in LEAGUES.items():
        ms = api.get(f"/leagues/{lid}/matches")
        ms = ms if isinstance(ms, list) else ms.get("matches") or []
        step = max(1, len(ms) // N)
        ok, seen, tot, got = 0, Counter(), Counter(), 0
        for m in ms[::step][:N]:
            try:
                rows = api.get(f"/matches/{m['id']}/players")
            except PitchError as e:
                print(name, m["id"], e.code, e)
                continue
            ok += 1
            for r in rows:
                got += 1
                for g, k, v in entries(r.get("stats")):
                    keys[g].add(k)
                    if HIT.search(k):
                        seen[k] += 1
                        tot[k] += v or 0
                        if "error" in k.lower() and v and len(sample) < 12:
                            sample.append((name, m["id"], r["player"].get("name"), k, v))
        print(f"{name}: {ok} partidas, {got} jogadores;", {k: f"soma {tot[k]:g} em {n} linhas" for k, n in seen.items()})
    print("PitchAPI chaves:", {g: sorted(k) for g, k in keys.items()})
    print("exemplos:", sample)

with ApiFootball(os.environ["APIFOOTBALL_KEY"], min_interval=0.5, max_requests=4) as af:
    fx = af.get("fixtures", league=71, season=2026, last=1)["response"][0]["fixture"]["id"]
    full = af.get("fixtures", ids=str(fx))["response"][0]
    print("API-Football jogador:", sorted(paths(full["players"][0]["players"][0]["statistics"])))
    print("API-Football time:", [s["type"] for s in full["statistics"][0]["statistics"]])
    print("API-Football eventos:", sorted({(e["type"], e["detail"]) for e in full["events"]}))
