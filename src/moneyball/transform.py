"""Converte respostas da API-Football em linhas para o banco. Funções puras, sem I/O."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime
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


# ---------- partidas e escalações ----------

PROFILES = ("gk", "cb", "fb", "dm", "b2b", "am", "w", "st")


def parse_grid(grid: Any) -> tuple[int, int] | None:
    """'2:4' -> (2, 4): linha (1 = goleiro, cresce para o ataque) e coluna dentro da linha."""
    m = re.fullmatch(r"\s*(\d+)\s*:\s*(\d+)\s*", str(grid or ""))
    return (int(m.group(1)), int(m.group(2))) if m else None


def slot_role(formation: str | None, grid: Any) -> str | None:
    """Função do titular pela formação do time e pela casa dele no desenho.

    Regras (as pontas de uma linha são as colunas 1 e n; o lado não importa):
      linha 1: goleiro. Defesa: com 4+ na linha, as pontas são laterais; o resto, zagueiros.
      Ataque (última linha): com 3+, as pontas são pontas; o resto, centroavantes.
      Meio, linha com 4+: as pontas são pontas, ou alas (lateral) na 1ª linha larga de quem joga com 3 zagueiros.
      Meio com uma linha só (4-3-3, 4-4-2, 3-5-2): o do centro de uma linha ímpar é volante; os outros, meias centrais.
      Meio com 2+ linhas: a mais recuada tem volantes (com 3+, só o do centro; os outros são meias centrais);
      a mais avançada tem meias ofensivos (com 3, as pontas são pontas; com 4+, o miolo é de meias centrais);
      as intermediárias são de meias centrais.
    """
    rc = parse_grid(grid)
    if not rc or not formation:
        return None
    try:
        lines = [1] + [int(x) for x in str(formation).strip().split("-")]
    except ValueError:
        return None
    if len(lines) < 3 or sum(lines) != 11 or min(lines) < 1:
        return None
    row, col = rc
    if not (1 <= row <= len(lines) and 1 <= col <= lines[row - 1]):
        return None
    n = lines[row - 1]
    outer = col in (1, n)
    if row == 1:
        return "gk"
    if row == 2:
        return "fb" if n >= 4 and outer else "cb"
    if row == len(lines):
        return "w" if n >= 3 and outer else "st"
    mids = lines[2:-1]
    idx, k = row - 3, len(mids)
    if n >= 4 and outer:
        first_wide = next(i for i, m in enumerate(mids) if m >= 4)
        return "fb" if lines[1] == 3 and idx == first_wide else "w"
    center = n % 2 == 1 and col == (n + 1) // 2
    if k == 1:
        return "dm" if n == 1 or center else "b2b"
    if idx == 0:
        return "dm" if n <= 2 or center else "b2b"
    if idx == k - 1:
        if n == 3 and outer:
            return "w"
        return "am" if n <= 3 else "b2b"
    return "b2b"


def _team(t: dict | None) -> dict | None:
    if not t or t.get("id") is None:
        return None
    return {"external_id": str(t["id"]), "name": t.get("name"), "logo_url": t.get("logo")}


def fixture_rows(item: dict) -> dict:
    """Um item de /fixtures: partida, status e os dois times."""
    f = item.get("fixture") or {}
    try:
        kickoff = datetime.fromisoformat(str(f.get("date"))) if f.get("date") else None
    except ValueError:
        kickoff = None
    return {"external_id": str(f["id"]), "kickoff": kickoff, "status": _get(f, "status", "short"),
            "round": _get(item, "league", "round"),
            "home_goals": _get(item, "goals", "home"), "away_goals": _get(item, "goals", "away"),
            "home": _team(_get(item, "teams", "home")), "away": _team(_get(item, "teams", "away"))}


FINISHED = ("FT", "AET", "PEN")


def lineup_rows(lineups: list[dict] | None) -> list[dict]:
    """O bloco 'lineups' de uma partida -> uma linha por jogador (titulares com função, reservas sem)."""
    out: dict[str, dict] = {}
    for block in lineups or []:
        team = _team(block.get("team"))
        if not team:
            continue
        formation = block.get("formation")
        for kind, starter in (("startXI", True), ("substitutes", False)):
            for entry in block.get(kind) or []:
                p = (entry or {}).get("player") or {}
                if p.get("id") is None:
                    continue
                ext = str(p["id"])
                if ext in out and out[ext]["starter"]:
                    continue  # o mesmo jogador duas vezes: vale a linha de titular
                rc = parse_grid(p.get("grid")) if starter else None
                out[ext] = {"player_external_id": ext, "player_name": p.get("name"), "team": team,
                            "starter": starter, "formation": formation,
                            "grid_row": rc[0] if rc else None, "grid_col": rc[1] if rc else None,
                            "api_pos": p.get("pos"),
                            "slot_role": slot_role(formation, p.get("grid")) if starter else None}
    return list(out.values())


def _small(v: Any) -> int | None:
    n = _int(v)
    return n if n is None or -32768 <= n <= 32767 else None


def match_player_rows(players: list[dict] | None) -> list[dict]:
    """O bloco 'players' de /fixtures?ids= -> uma linha por jogador com as estatísticas daquela partida.
    Quem estava no banco e não entrou (minutos vazios ou 0) fica de fora."""
    out: dict[str, dict] = {}
    for block in players or []:
        team = _team(block.get("team"))
        if not team:
            continue
        for entry in block.get("players") or []:
            p = (entry or {}).get("player") or {}
            st = ((entry or {}).get("statistics") or [{}])[0] or {}
            mins = _small(_get(st, "games", "minutes"))
            if p.get("id") is None or not mins:
                continue
            g = lambda *path: _small(_get(st, *path))  # noqa: E731
            out[str(p["id"])] = {
                "player_external_id": str(p["id"]), "player_name": p.get("name"), "team": team,
                "minutes": mins, "rating": _num(_get(st, "games", "rating")),
                "substitute": _get(st, "games", "substitute"), "captain": _get(st, "games", "captain"),
                "goals": g("goals", "total"), "assists": g("goals", "assists"), "conceded": g("goals", "conceded"),
                "saves": g("goals", "saves"), "shots": g("shots", "total"), "shots_on": g("shots", "on"),
                "passes": g("passes", "total"), "key_passes": g("passes", "key"),
                "tackles": g("tackles", "total"), "blocks": g("tackles", "blocks"), "interceptions": g("tackles", "interceptions"),
                "duels": g("duels", "total"), "duels_won": g("duels", "won"),
                "dribbles": g("dribbles", "attempts"), "dribbles_won": g("dribbles", "success"),
                "fouls_drawn": g("fouls", "drawn"), "fouls_committed": g("fouls", "committed"),
                "yellow": g("cards", "yellow"), "red": g("cards", "red"), "pen_scored": g("penalty", "scored")}
    return list(out.values())


def goal_rows(events: list[dict] | None) -> list[dict]:
    """Os gols de uma partida (evento 'Goal', menos pênalti perdido e disputa de pênaltis), em ordem, com o minuto e o time do evento."""
    out = []
    for ev in events or []:
        if (ev or {}).get("type") != "Goal" or "Missed" in str(ev.get("detail") or ""):
            continue
        if "shootout" in str(ev.get("comments") or "").lower():   # disputa de pênaltis (copa): não é gol do jogo
            continue
        out.append({"seq": len(out) + 1, "minute": _small(_get(ev, "time", "elapsed")), "extra": _small(_get(ev, "time", "extra")),
                    "team": _team(ev.get("team")), "own_goal": ev.get("detail") == "Own Goal",
                    "penalty": ev.get("detail") == "Penalty"})
    return out
