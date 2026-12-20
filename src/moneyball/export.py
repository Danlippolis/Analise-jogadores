"""Exporta as views do mart para o JSON que a página lê (site/data.json)."""
from __future__ import annotations

import json
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import psycopg


def _plain(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


def build(conn: psycopg.Connection) -> dict:
    comps = conn.execute("""SELECT DISTINCT competition_id, competition, season FROM mart.player_card
                            ORDER BY season DESC, competition""").fetchall()
    metrics = conn.execute("SELECT metric, label_pt, direction, kind FROM mart.metric_def ORDER BY metric").fetchall()
    weights: dict[str, list] = {}
    for profile, metric, weight in conn.execute("SELECT profile, metric, weight FROM mart.profile_weight ORDER BY profile, weight DESC, metric"):
        weights.setdefault(profile, []).append([metric, float(weight)])
    settings = dict(conn.execute("SELECT key, value FROM etl.setting").fetchall())
    last_run = conn.execute("""SELECT finished_at, status FROM etl.load_run WHERE status IN ('ok', 'failed')
                               ORDER BY run_id DESC LIMIT 1""").fetchone()

    cur = conn.execute("SELECT * FROM mart.player_card ORDER BY competition_id, season, player_id")
    cols = [d.name for d in cur.description]
    players = {}
    for row in cur:
        r = dict(zip(cols, map(_plain, row)))
        players[(r["player_id"], r["competition_id"], r["season"])] = {
            "id": r["player_id"], "comp": r["competition_id"], "season": r["season"],
            "name": r["name"], "team": r["team"], "teams": r["teams"], "nat": r["nationality"], "age": r["age"],
            "photo": r["photo_url"], "pos": r["position"], "group": r["position_group"], "manual": r["group_is_manual"],
            "apps": r["appearances"], "mins": r["minutes"], "rating": r["rating"],
            "score": r["score"], "coverage": r["coverage"],
            "wage": r["wage_annual"], "wageCur": r["wage_currency"], "wageVerified": r["wage_verified"],
            "value": r["market_value"], "valueCur": r["market_value_currency"],
            "m": {},
        }
    for pid, comp, season, metric, value, pct in conn.execute(
            "SELECT player_id, competition_id, season, metric, value, percentile FROM mart.player_percentile"):
        p = players.get((pid, comp, season))
        if p is not None:
            p["m"][metric] = [round(float(value), 4), None if pct is None else float(pct)]

    return {
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "lastLoad": {"at": _plain(last_run[0]), "status": last_run[1]} if last_run else None,
        "settings": {"minMinutes": int(settings.get("min_minutes", 450)), "minAttempts": int(settings.get("min_attempts", 5))},
        "competitions": [{"id": c, "name": n, "season": s} for c, n, s in comps],
        "metrics": [{"key": m, "label": l, "dir": d, "kind": k} for m, l, d, k in metrics],
        "weights": weights,
        "players": list(players.values()),
    }


def write(conn: psycopg.Connection, out: Path) -> dict:
    data = build(conn)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(out)  # troca atômica: a página nunca lê um arquivo pela metade
    return {"players": len(data["players"]), "competitions": len(data["competitions"]), "bytes": out.stat().st_size}
