"""Respostas de exemplo no formato da API-Football v3, para testar sem rede e sem gastar cota.
Jogadores e números inventados."""
from __future__ import annotations

import random

from moneyball.api_football import PlanLimit

LEAGUE, SEASON = 71, 2026
TEAMS = [(1001, "Time A"), (1002, "Time B"), (1003, "Time C")]
POSITIONS = ["Goalkeeper", "Defender", "Defender", "Midfielder", "Midfielder", "Attacker"]


def leagues_body(league: int = LEAGUE) -> dict:
    return {"get": "leagues", "errors": [], "results": 1, "paging": {"current": 1, "total": 1}, "response": [{
        "league": {"id": league, "name": {71: "Serie A", 72: "Serie B"}.get(league, f"Liga {league}"), "type": "League", "logo": "x.png"},
        "country": {"name": "Brazil", "code": "BR"},
        "seasons": [{"year": 2025, "start": "2025-03-29", "end": "2025-12-07", "current": False},
                    {"year": SEASON, "start": "2026-01-28", "end": "2026-12-02", "current": True}]}]}


def _stat(team: tuple[int, str], pos: str, minutes: int, rnd: random.Random, league: int = LEAGUE) -> dict:
    n = minutes / 90
    r = lambda k: int(rnd.random() * k * n)  # noqa: E731
    shots = r(2)
    duels = r(12) + 1
    return {
        "team": {"id": team[0], "name": team[1], "logo": "t.png"},
        "league": {"id": league, "name": "Serie A", "country": "Brazil", "season": SEASON},
        "games": {"appearences": max(1, int(n)), "lineups": int(n), "minutes": minutes, "number": None,
                  "position": pos, "rating": f"{6.3 + rnd.random():.6f}", "captain": False},
        "substitutes": {"in": 1, "out": 2, "bench": 3},
        "shots": {"total": shots, "on": shots // 2},
        "goals": {"total": r(0.4), "conceded": r(1.2) if pos == "Goalkeeper" else 0, "assists": r(0.3),
                  "saves": r(3) if pos == "Goalkeeper" else None},
        "passes": {"total": r(45), "key": r(1.5), "accuracy": 30},
        "tackles": {"total": r(3), "blocks": r(1), "interceptions": r(2)},
        "duels": {"total": duels, "won": duels // 2},
        "dribbles": {"attempts": r(2) + 5, "success": 3, "past": r(1)},
        "fouls": {"drawn": r(2), "committed": r(1.5)},
        "cards": {"yellow": r(0.2), "yellowred": 0, "red": 0},
        "penalty": {"won": None, "commited": None, "scored": 1 if pos == "Attacker" else 0, "missed": 0, "saved": None},
    }


def players_items(n_players: int = 45, seed: int = 7, league: int = LEAGUE, id_offset: int = 0,
                  teams: list | None = None) -> list[dict]:
    rnd = random.Random(seed)
    teams = teams or TEAMS
    items = []
    for i in range(n_players):
        pos = POSITIONS[i % len(POSITIONS)]
        team = teams[i % len(teams)]
        stats = [_stat(team, pos, rnd.randint(0, 2400), rnd, league=league)]
        if i == 3:  # trocou de time no meio do campeonato
            stats.append(_stat(teams[(i + 1) % 3], pos, 600, rnd, league=league))
        if i == 4:  # também jogou outra competição: deve ser ignorada
            stats.append(_stat(team, pos, 900, rnd, league=73))
        items.append({"player": {"id": 50000 + id_offset + i, "name": f"Jogador {i}", "firstname": "J", "lastname": str(i),
                                 "age": 25, "birth": {"date": "2000-05-17", "place": "São Paulo", "country": "Brazil"},
                                 "nationality": "Brazil", "height": "181 cm", "weight": "77 kg",
                                 "injured": False, "photo": "p.png"},
                      "statistics": stats})
    return items


def players_pages(n_players: int = 45, per_page: int = 20, seed: int = 7) -> list[dict]:
    """Páginas da liga inteira (formato de /players?league=&season=)."""
    return _paginate(players_items(n_players, seed), per_page)


def _paginate(items: list[dict], per_page: int = 20) -> list[dict]:
    chunks = [items[i:i + per_page] for i in range(0, len(items), per_page)] or [[]]
    return [{"get": "players", "errors": [], "results": len(c), "paging": {"current": k + 1, "total": len(chunks)},
             "response": c} for k, c in enumerate(chunks)]


def teams_body(teams: list | None = None) -> dict:
    teams = teams or TEAMS
    return {"get": "teams", "errors": [], "results": len(teams), "paging": {"current": 1, "total": 1},
            "response": [{"team": {"id": t, "name": n, "country": "Brazil", "logo": "t.png"}, "venue": {}} for t, n in teams]}


class FakeApi:
    """Mesma interface de ApiFootball (get/pages/requests_used). Responde /players por time, como a API,
    e pode imitar o limite de páginas do plano grátis (page_cap)."""

    def __init__(self, items: list[dict] | None = None, per_page: int = 20, page_cap: int | None = None,
                 league: int = LEAGUE, teams: list | None = None) -> None:
        self.items = items if items is not None else players_items(league=league, teams=teams)
        self.league, self.teams = league, teams
        self.per_page, self.page_cap = per_page, page_cap
        self.requests_used = 0

    def get(self, endpoint: str, **params) -> dict:
        self.requests_used += 1
        if endpoint == "leagues":
            return leagues_body(params.get("id", self.league))
        if endpoint == "teams":
            return teams_body(self.teams)
        if endpoint == "players":
            page = params.get("page", 1)
            if self.page_cap and page > self.page_cap:
                raise PlanLimit(f"plan: Free plans are limited to a maximum value of {self.page_cap} for the Page parameter")
            team = params.get("team")
            items = [it for it in self.items
                     if team is None or any(str(st["team"]["id"]) == str(team) for st in it["statistics"])]
            return _paginate(items, self.per_page)[page - 1]
        raise KeyError(endpoint)

    def pages(self, endpoint: str, **params):
        page = 1
        while True:
            try:
                body = self.get(endpoint, **params, page=page)
            except PlanLimit:
                if page > 1:
                    return
                raise
            yield page, body
            if page >= body["paging"]["total"]:
                return
            page += 1
