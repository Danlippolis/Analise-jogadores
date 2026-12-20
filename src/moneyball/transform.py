"""Converte respostas da API-Football em linhas para o banco. Funções puras, sem I/O."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from typing import Any

SOURCE = "api_football"


def payload_hash(payload: Any) -> str:
    """sha256 do JSON canônico (chaves ordenadas): a mesma resposta dá o mesmo hash."""
    canon = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canon.encode()).hexdigest()


def _int(v: Any) -> int | None:
    if v is None or v == "":
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        try:
            return int(float(v))
        except (TypeError, ValueError):
            return None


def _num(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _measure(v: Any, lo: int, hi: int) -> int | None:
    """'178 cm' / '72 kg' -> 178 / 72; fora da faixa plausível vira None."""
    if not v:
        return None
    m = re.search(r"\d+", str(v))
    n = int(m.group()) if m else None
    return n if n is not None and lo <= n <= hi else None


def _date(v: Any) -> date | None:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def _get(d: dict | None, *path: str) -> Any:
    for k in path:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def league_rows(item: dict) -> tuple[dict, list[dict]]:
    """Um item de /leagues -> (competição, temporadas)."""
    lg, country = item.get("league", {}), item.get("country", {})
    comp = {
        "external_id": str(lg["id"]),
        "name": lg.get("name"),
        "country": country.get("name"),
        "kind": lg.get("type"),
        "logo_url": lg.get("logo"),
    }
    seasons = [
        {
            "season": _int(s.get("year")),
            "start_date": _date(s.get("start")),
            "end_date": _date(s.get("end")),
            "is_current": bool(s.get("current")),
        }
        for s in item.get("seasons", [])
        if _int(s.get("year")) is not None
    ]
    return comp, seasons


def team_rows(item: dict) -> dict:
    """Um item de /teams -> time."""
    t = item.get("team", {})
    return {"external_id": str(t["id"]), "name": t.get("name"), "country": t.get("country"), "logo_url": t.get("logo")}


def player_rows(item: dict, league_id: int, season: int) -> tuple[dict, list[dict], list[dict]]:
    """Um item de /players -> (jogador, times, estatísticas por time).

    Só fica a estatística da competição e temporada pedidas: a API pode mandar outras.
    """
    p = item["player"]
    player = {
        "external_id": str(p["id"]),
        "name": p.get("name") or " ".join(x for x in (p.get("firstname"), p.get("lastname")) if x),
        "first_name": p.get("firstname"),
        "last_name": p.get("lastname"),
        "birth_date": _date(_get(p, "birth", "date")),
        "birth_place": _get(p, "birth", "place"),
        "birth_country": _get(p, "birth", "country"),
        "nationality": p.get("nationality"),
        "height_cm": _measure(p.get("height"), 140, 220),
        "weight_kg": _measure(p.get("weight"), 40, 130),
        "photo_url": p.get("photo"),
    }
    teams: list[dict] = []
    stats: list[dict] = []
    for st in item.get("statistics", []):
        if _int(_get(st, "league", "id")) != league_id or _int(_get(st, "league", "season")) != season:
            continue
        team = st.get("team") or {}
        if team.get("id") is None:
            continue
        teams.append({"external_id": str(team["id"]), "name": team.get("name"), "logo_url": team.get("logo")})
        g = lambda *path: _int(_get(st, *path))  # noqa: E731
        shots_total, shots_on = g("shots", "total"), g("shots", "on")
        duels_total, duels_won = g("duels", "total"), g("duels", "won")
        stats.append({
            "team_external_id": str(team["id"]),
            "position": _get(st, "games", "position"),
            "appearances": g("games", "appearences"),  # grafia da própria API
            "lineups": g("games", "lineups"),
            "minutes": g("games", "minutes"),
            "rating": _round2(_num(_get(st, "games", "rating"))),
            "captain": _get(st, "games", "captain"),
            "sub_in": g("substitutes", "in"),
            "sub_out": g("substitutes", "out"),
            "bench": g("substitutes", "bench"),
            "shots_total": shots_total,
            # a fonte às vezes manda mais chutes no gol que chutes: limita para não quebrar a constraint
            "shots_on": min(shots_on, shots_total) if shots_on is not None and shots_total is not None else shots_on,
            "goals": g("goals", "total"),
            "goals_conceded": g("goals", "conceded"),
            "assists": g("goals", "assists"),
            "saves": g("goals", "saves"),
            "passes_total": g("passes", "total"),
            "passes_key": g("passes", "key"),
            "passes_accuracy_raw": g("passes", "accuracy"),
            "tackles": g("tackles", "total"),
            "blocks": g("tackles", "blocks"),
            "interceptions": g("tackles", "interceptions"),
            "duels_total": duels_total,
            "duels_won": min(duels_won, duels_total) if duels_won is not None and duels_total is not None else duels_won,
            "dribbles_attempts": g("dribbles", "attempts"),
            "dribbles_success": g("dribbles", "success"),
            "dribbled_past": g("dribbles", "past"),
            "fouls_drawn": g("fouls", "drawn"),
            "fouls_committed": g("fouls", "committed"),
            "yellow": g("cards", "yellow"),
            "yellow_red": g("cards", "yellowred"),
            "red": g("cards", "red"),
            "pen_won": g("penalty", "won"),
            "pen_committed": g("penalty", "commited"),  # grafia da própria API
            "pen_scored": g("penalty", "scored"),
            "pen_missed": g("penalty", "missed"),
            "pen_saved": g("penalty", "saved"),
        })
    return player, teams, stats


def _round2(v: float | None) -> float | None:
    return None if v is None else round(v, 2)


def merge_team_stats(stats: list[dict]) -> list[dict]:
    """A API pode repetir o mesmo time numa resposta: soma as linhas repetidas para não violar a chave."""
    out: dict[str, dict] = {}
    for s in stats:
        k = s["team_external_id"]
        if k not in out:
            out[k] = dict(s)
            continue
        cur = out[k]
        for key, v in s.items():
            if isinstance(v, int) and not isinstance(v, bool) and isinstance(cur.get(key), int):
                cur[key] = cur[key] + v
            elif cur.get(key) is None:
                cur[key] = v
    return list(out.values())
