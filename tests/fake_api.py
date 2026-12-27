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
        "league": {"id": league, "name": {71: "Serie A", 72: "Serie B", 73: "Copa Do Brasil"}.get(league, f"Liga {league}"),
                   "type": "Cup" if league == 73 else "League", "logo": "x.png"},
        "country": {"name": "Brazil", "code": "BR"},
        "seasons": [{"year": 2025, "start": "2025-03-29", "end": "2025-12-07", "current": False},
                    {"year": 2024, "start": "2024-04-13", "end": "2024-12-08", "current": False},
                    {"year": SEASON, "start": "2026-01-28", "end": "2026-12-02", "current": True}]}]}


def _stat(team: tuple[int, str], pos: str, minutes: int, rnd: random.Random, league: int = LEAGUE, season: int = SEASON) -> dict:
    n = minutes / 90
    r = lambda k: int(rnd.random() * k * n)  # noqa: E731
    shots = r(2)
    duels = r(12) + 1
    return {
        "team": {"id": team[0], "name": team[1], "logo": "t.png"},
        "league": {"id": league, "name": "Serie A", "country": "Brazil", "season": season},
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
                  teams: list | None = None, season: int = SEASON) -> list[dict]:
    rnd = random.Random(seed)
    teams = teams or TEAMS
    items = []
    for i in range(n_players):
        pos = POSITIONS[i % len(POSITIONS)]
        team = teams[i % len(teams)]
        stats = [_stat(team, pos, rnd.randint(0, 2400), rnd, league=league, season=season)]
        if i == 3:  # trocou de time no meio do campeonato
            stats.append(_stat(teams[(i + 1) % 3], pos, 600, rnd, league=league, season=season))
        if i == 4:  # também jogou outra competição: deve ser ignorada
            stats.append(_stat(team, pos, 900, rnd, league=73, season=season))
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


FORMATION = "4-2-3-1"
GRIDS = ["1:1", "2:1", "2:2", "2:3", "2:4", "3:1", "3:2", "4:1", "4:2", "4:3", "5:1"]
# função de cada casa no 4-2-3-1: goleiro, lateral, zagueiro, zagueiro, lateral, volante, volante, ponta, meia, ponta, centro
GRID_ROLES = ["gk", "fb", "cb", "cb", "fb", "dm", "dm", "w", "am", "w", "st"]


def fixtures(teams: list, league: int = LEAGUE, repeats: int = 4, unfinished: int = 2, season: int = SEASON) -> list[dict]:
    """Turno e returno repetidos: com 3 times, 12 partidas e 8 por time; as últimas ainda não jogadas."""
    pairs = [(a, b) for i, a in enumerate(teams) for b in teams[i + 1:]]
    out = []
    for r in range(repeats):
        for a, b in pairs:
            home, away = (a, b) if r % 2 == 0 else (b, a)
            # o primeiro time da lista ganha em casa por 2 a 1 e empata fora; os outros empatam 1 a 1
            hg = 2 if home == teams[0] else 1
            out.append({"fixture": {"id": (season - 2000) * 100000 + 9000 + league * 100 + len(out),
                                    "date": f"{season}-0{1 + r}-1{len(out) % 9}T19:00:00+00:00",
                                    "status": {"short": "FT"}},
                        "league": {"id": league, "season": season, "round": f"Regular Season - {r + 1}"},
                        "goals": {"home": hg, "away": 1},
                        "teams": {"home": {"id": home[0], "name": home[1], "logo": "t.png"},
                                  "away": {"id": away[0], "name": away[1], "logo": "t.png"}}})
    for f in out[len(out) - unfinished:]:
        f["fixture"]["status"]["short"] = "NS"
    return out


def team_lineup(items: list[dict], team: tuple[int, str], k: int) -> dict:
    """Os 11 primeiros do elenco (pelo time principal) no 4-2-3-1 e mais 4 no banco. Em 1 de cada 4 jogos
    o 6º e o 8º trocam de casa (volante <-> ponta), para a função não ser sempre 100%."""
    squad = sorted((it["player"] for it in items if it["statistics"][0]["team"]["id"] == team[0]), key=lambda p: p["id"])
    grids = GRIDS[:]
    if k % 4 == 0:
        grids[5], grids[7] = grids[7], grids[5]
    xi = [{"player": {"id": p["id"], "name": p["name"], "number": n + 1, "pos": "M", "grid": g}}
          for n, (p, g) in enumerate(zip(squad[:11], grids))]
    subs = [{"player": {"id": p["id"], "name": p["name"], "number": 20 + n, "pos": "M", "grid": None}}
            for n, p in enumerate(squad[11:15])]
    return {"team": {"id": team[0], "name": team[1], "logo": "t.png"}, "formation": FORMATION,
            "startXI": xi, "substitutes": subs, "coach": {}}


class FakeApi:
    """Mesma interface de ApiFootball (get/pages/requests_used). Responde /players por time, como a API,
    e pode imitar o limite de páginas do plano grátis (page_cap)."""

    def __init__(self, items: list[dict] | None = None, per_page: int = 20, page_cap: int | None = None,
                 league: int = LEAGUE, teams: list | None = None, lineups_in_ids: bool = True,
                 season: int = SEASON, unfinished: int = 2) -> None:
        self.items = items if items is not None else players_items(league=league, teams=teams, season=season)
        self.fixtures = fixtures(teams or TEAMS, league, unfinished=unfinished, season=season)
        self.lineups_in_ids = lineups_in_ids  # False: imita resposta de ?ids= sem o bloco de escalação
        self.teams_list = teams or TEAMS
        self.calls: list[tuple[str, dict]] = []
        self.league, self.teams = league, teams
        self.per_page, self.page_cap = per_page, page_cap
        self.requests_used = 0

    def team_stats(self, f: dict) -> list[dict]:
        """Estatísticas da partida: o primeiro time da lista sempre tem 60% de posse, os outros 40%."""
        def block(team, poss):
            return {"team": {"id": team["id"], "name": team["name"]},
                    "statistics": [{"type": "Ball Possession", "value": f"{poss}%"},
                                   {"type": "Total Shots", "value": 12}, {"type": "expected_goals", "value": "1.20"}]}
        first = (self.teams_list[0][0] if self.teams_list else None)
        h, a = f["teams"]["home"], f["teams"]["away"]
        hp = 60 if h["id"] == first else 40 if a["id"] == first else 50
        return [block(h, hp), block(a, 100 - hp)]

    def lineups(self, ext: str) -> list[dict]:
        k, f = next((k, f) for k, f in enumerate(self.fixtures) if str(f["fixture"]["id"]) == str(ext))
        home, away = f["teams"]["home"], f["teams"]["away"]
        return [team_lineup(self.items, (home["id"], home["name"]), k), team_lineup(self.items, (away["id"], away["name"]), k)]

    def match_players(self, ext: str) -> tuple[list[dict], list[dict]]:
        """Jogo a jogo da partida: os 11 titulares (dois saem aos 70) e dois reservas que entram aos 70; os gols
        do placar, do centroavante (último titular), aos 15 e 75 para o mandante e aos 40 para o visitante."""
        k, f = next((k, f) for k, f in enumerate(self.fixtures) if str(f["fixture"]["id"]) == str(ext))
        blocks, events = [], []
        for side, minute_list in (("home", [15, 75]), ("away", [40])):
            lu = self.lineups(ext)[0 if side == "home" else 1]
            team = lu["team"]
            xi = [e["player"] for e in lu["startXI"]]
            subs = [e["player"] for e in lu["substitutes"]][:2]
            entries = []
            for n, p in enumerate(xi + subs):
                starter = n < 11
                mins = (70 if n in (9, 10) else 90) if starter else 20
                entries.append({"player": {"id": p["id"], "name": p["name"]}, "statistics": [{
                    "games": {"minutes": mins, "rating": str(round(6 + ((p["id"] * 7 + k * 3) % 20) / 10, 1)), "substitute": not starter, "captain": n == 0},
                    "goals": {"total": None, "assists": None, "conceded": 0, "saves": None},
                    "shots": {"total": 1 + (p["id"] + k) % 3, "on": (p["id"] + k) % 2}, "passes": {"total": 20 + (p["id"] + k) % 30, "key": (p["id"] + k) % 3, "accuracy": "80"},
                    "tackles": {"total": (p["id"] + k) % 4, "blocks": 0, "interceptions": (p["id"] + 2 * k) % 3},
                    "duels": {"total": 8, "won": 3 + (p["id"] + k) % 4}, "dribbles": {"attempts": 2, "success": (p["id"] + k) % 3, "past": None},
                    "fouls": {"drawn": 1, "committed": (p["id"] + k) % 2}, "cards": {"yellow": 0, "red": 0}, "penalty": {"scored": 0}}]})
            goals = f["goals"][side]
            scorer = xi[10]
            for m in minute_list[:goals]:
                events.append({"time": {"elapsed": m, "extra": None}, "team": {"id": team["id"], "name": team["name"]},
                               "player": {"id": scorer["id"]}, "type": "Goal", "detail": "Normal Goal"})
                entries[10]["statistics"][0]["goals"]["total"] = (entries[10]["statistics"][0]["goals"]["total"] or 0) + 1
            blocks.append({"team": {"id": team["id"], "name": team["name"]}, "players": entries})
        events.append({"time": {"elapsed": 70, "extra": None}, "team": blocks[0]["team"], "type": "subst", "detail": "Substitution 1"})
        return blocks, sorted(events, key=lambda e: e["time"]["elapsed"])

    def get(self, endpoint: str, **params) -> dict:
        self.requests_used += 1
        self.calls.append((endpoint, params))
        if endpoint == "transfers":
            # cada jogador do time chegou em 2025: o primeiro por € 2.5M, o segundo emprestado, o resto sem info
            lu = next((l for f in self.fixtures for l in self.lineups(f["fixture"]["id"])
                       if str(l["team"]["id"]) == str(params["team"])), None)
            resp = []
            for n, e in enumerate((lu or {}).get("startXI", [])):
                kind = "€ 2.5M" if n == 0 else "Loan" if n == 1 else "N/A"
                resp.append({"player": {"id": e["player"]["id"]}, "transfers": [
                    {"date": "2025-07-01", "type": kind, "teams": {"in": {"id": int(params["team"]), "name": lu["team"]["name"]},
                                                                  "out": {"id": 1, "name": "Antigo FC"}}}]})
            return {"get": "transfers", "errors": [], "results": len(resp), "response": resp}
        if endpoint == "fixtures" and "ids" in params:
            ids = str(params["ids"]).split("-")
            assert len(ids) <= 20, "a API aceita até 20 ids"
            resp = [dict(f, **({"lineups": self.lineups(i)} if self.lineups_in_ids else {}),
                         **({"players": self.match_players(i)[0], "events": self.match_players(i)[1]}
                            if f["fixture"]["status"]["short"] == "FT" else {}),
                         statistics=self.team_stats(f))
                    for i in ids for f in self.fixtures if str(f["fixture"]["id"]) == i]
            return {"get": "fixtures", "errors": [], "results": len(resp), "response": resp}
        if endpoint == "fixtures":
            return {"get": "fixtures", "errors": [], "results": len(self.fixtures), "response": self.fixtures}
        if endpoint == "fixtures/lineups":
            return {"get": "fixtures/lineups", "errors": [], "response": self.lineups(params["fixture"])}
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
