"""Distância das ligas para goleiros por tipo de troca: qual versão erra menos em quem trocou (medida sem ele)? Só lê."""
import os
import random

import psycopg

from moneyball.calibrate import REFERENCE
from moneyball.gk_level import MIN_MINUTES, error, gaps, pairs, persistence

BR = {REFERENCE, "72"}
with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
    rows = conn.execute(
        """SELECT s.player_id, x.external_id, s.season, s.position_group, ps.minutes,
                  least(3, greatest(-3, (s.raw - s.raw_mu) / nullif(s.raw_sd, 0)))::float
           FROM mart.player_score s JOIN mart.player_season ps USING (player_id, competition_id, season)
           JOIN core.external_id x ON x.source = 'api_football' AND x.entity = 'competition' AND x.internal_id = s.competition_id
           WHERE ps.minutes >= %s AND s.raw IS NOT NULL AND s.raw_sd > 0""", (MIN_MINUTES,)).fetchall()
gk = [r for r in rows if r[3] in ("gk", "GK")]
leagues = sorted({r[1] for r in rows} - {REFERENCE})
f_stay, f_move = pairs([r for r in rows if r[3] not in ("gk", "GK")])
stay, move = pairs(gk)
beta, field = persistence(stay), gaps(f_move, persistence(f_stay), leagues)
only_b = {lg: (g if lg == "72" else 0.0) for lg, g in field.items()}
loo = lambda pid: [p for p in move if p[0] != pid]
opts = {"zero": lambda pid: {}, "linha": lambda pid: field, "meia linha": lambda pid: {k: v / 2 for k, v in field.items()},
        **{f"usado n0={n}": (lambda pid, n=n: gaps(loo(pid), beta, leagues, field, n)) for n in (5, 20, 40, 80)},
        "so Serie B": lambda pid: gaps(loo(pid), beta, leagues, only_b, 40)}
kind = lambda p: "Brasil A-B" if {p[1], p[2]} <= BR else "Brasil-Europa" if {p[1], p[2]} & BR else "Europa-Europa"
cache = {n: {pid: f(pid) for pid in {p[0] for p in move}} for n, f in opts.items()}
rnd = random.Random(1)
for k in ("Brasil A-B", "Brasil-Europa", "Europa-Europa", "tudo"):
    sub = [p for p in move if k == "tudo" or kind(p) == k]
    ids = sorted({p[0] for p in sub})
    print(f"\n== {k}: {len(sub)} trocas, {len(ids)} goleiros, beta {beta:.2f}")
    for n in opts:
        g = cache[n]
        by = {i: [p for p in sub if p[0] == i] for i in ids}
        boot = []
        for _ in range(1000):
            s = [p for i in rnd.choices(ids, k=len(ids)) for p in by[i]]
            boot.append(error(s, beta, lambda pid: g[pid]) - error(s, beta, lambda pid: {}))
        boot.sort()
        e = error(sub, beta, lambda pid: g[pid])
        print(f"{n:14s} erro {e:.3f}  contra zero {e - error(sub, beta, lambda pid: {}):+.3f}  (95%: {boot[25]:+.3f} a {boot[975]:+.3f})")
print("\ntrocas com a Europa: x = sigma antes, y = sigma depois na liga nova")
for p in sorted((p for p in move if kind(p) != "Brasil A-B"), key=lambda p: (kind(p), p[1], p[2])):
    print(f"{kind(p):14s} {p[1]:>4s} -> {p[2]:>4s}  x {p[3]:+.2f}  y {p[4]:+.2f}  previsto linha {beta * p[3] + field[p[1]] - field[p[2]]:+.2f}")
