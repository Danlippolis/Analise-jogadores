"""Métricas avançadas da PitchAPI (pitchapi.dev): passes e conduções progressivas, ações que geram finalização,
xA, xG na construção, ameaça esperada (xT), cortes e duelos aéreos de cada jogador em cada jogo.

Roda sozinha, sem ninguém olhando (secret PITCHAPI_KEY no GitHub):

1. GET /leagues: casa cada competição nossa com uma liga da PitchAPI (país + nome). Corrige à mão, se um dia
   errar, pelo etl.setting 'pitchapi_leagues' ({"71": "l_..."}, liga da API-Football -> liga da PitchAPI).
2. GET /leagues/{id}/matches?season=...: partidas jogadas de cada temporada que temos. Temporada encerrada é
   pedida uma vez; a atual, a cada rodada. Cada partida é casada com a nossa (mesma competição e temporada, data
   com até 1 dia de diferença, placar e nomes dos times; depois, pelos times já casados, até 3 dias).
3. GET /matches/{id}/advanced/players: a linha de cada jogador. O jogador vira nosso pelo nome dentro do mesmo
   time e jogo (o vínculo fica em core.external_id e vale para os próximos jogos). Se sobrar um só de cada lado
   com os mesmos minutos, também casa, só naquele jogo.

O plano grátis cobre a temporada atual e a anterior de cada liga; as mais antigas respondem PLAN_UPGRADE_REQUIRED
e ficam marcadas ('plan'), sem novo pedido até a próxima virada de temporada. Partida sem análise
(ANALYTICS_UNAVAILABLE) é pedida de novo até 7 dias depois do jogo.
"""
from __future__ import annotations

import json
import logging
import re
import time
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx
import psycopg

from .market import name_score, words

log = logging.getLogger(__name__)
BASE_URL = "https://api.pitchapi.dev/v1"
SOURCE = "pitchapi"
RETRY_DAYS = 7          # partida sem análise: tenta de novo até 7 dias depois do jogo
NAME_MIN = 0.5          # metade das palavras do nome em comum (a menor das duas listas)
COUNTRY = {             # país da competição (core.competition.country) -> códigos que a PitchAPI pode usar
    "brazil": {"BR", "BRA"}, "england": {"GB", "ENG", "EN", "GB-ENG", "UK"}, "spain": {"ES", "ESP"},
    "italy": {"IT", "ITA"}, "france": {"FR", "FRA"}, "germany": {"DE", "GER", "DEU"},
    "portugal": {"PT", "POR", "PRT"}, "netherlands": {"NL", "NED", "NLD"}, "argentina": {"AR", "ARG"},
}
NOT_MAIN = ("women", "femin", "u17", "u19", "u20", "u21", "u23", "youth", "cup", "copa", "coppa", "coupe",
            "playoff", "reserve", "primavera")
CLUB_STOP = {"fc", "ec", "sc", "ac", "cf", "afc", "cd", "ud", "sd", "ca", "se", "club", "clube", "de", "da", "do",
             "esporte", "futebol", "football", "calcio", "sport", "sporting", "rj", "sp", "mg", "pr", "rs", "ba"}


class PitchError(RuntimeError):
    def __init__(self, message: str, code: str | None = None, status: int | None = None):
        super().__init__(message)
        self.code, self.status = code, status


class Budget(PitchError):
    """Acabou o teto de pedidos desta rodada."""


@dataclass
class PitchApi:
    key: str
    max_requests: int = 5000
    min_interval: float = 0.11      # 600 pedidos/min no plano grátis
    timeout: float = 30.0
    requests_used: int = 0
    transport: httpx.BaseTransport | None = field(default=None, repr=False)   # para testes
    _last: float = field(default=0.0, repr=False)
    _client: httpx.Client | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        self._client = httpx.Client(base_url=BASE_URL, timeout=self.timeout, transport=self.transport,
                                    headers={"X-API-KEY": self.key, "User-Agent": "analise-jogadores"})

    def close(self) -> None:
        if self._client:
            self._client.close()

    def __enter__(self) -> "PitchApi":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def get(self, path: str, **params: Any) -> Any:
        """GET com ritmo, até 4 tentativas em 429/5xx/rede (respeita Retry-After) e o envelope {"data"|"error"}."""
        if self.requests_used >= self.max_requests:
            raise Budget(f"teto de {self.max_requests} pedidos desta rodada")
        for attempt in range(4):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            self.requests_used += 1
            try:
                r = self._client.get(path, params={k: v for k, v in params.items() if v is not None})
            except httpx.TransportError as e:
                log.warning("%s: %s, tentativa %s", path, type(e).__name__, attempt + 1)
                time.sleep(2 * (attempt + 1))
                continue
            if r.status_code == 429 or r.status_code >= 500:
                ra = r.headers.get("Retry-After")
                pause = float(ra) if ra and ra.replace(".", "", 1).isdigit() else 2.0 * (attempt + 1)
                log.warning("%s: HTTP %s, espera %.0f s", path, r.status_code, pause)
                time.sleep(min(pause, 120))
                continue
            try:
                body = r.json()
            except ValueError:
                raise PitchError(f"{path}: resposta sem JSON (HTTP {r.status_code})", status=r.status_code)
            err = body.get("error") if isinstance(body, dict) else None
            if err or r.status_code >= 400:
                err = err or {}
                raise PitchError(f"{path}: {err.get('message') or r.status_code}", code=err.get("code"),
                                 status=r.status_code)
            return body.get("data", body) if isinstance(body, dict) else body
        raise PitchError(f"{path}: sem resposta depois de 4 tentativas")


# ---------------------------------------------------------------- casamento de nomes

def compact(text: str | None) -> str:
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", t)


def club_words(name: str | None) -> set[str]:
    return words(name) - CLUB_STOP


def team_sim(a: str | None, b: str | None) -> float:
    ca, cb = compact(a), compact(b)
    if ca and ca == cb:
        return 1.0
    return name_score(club_words(a), club_words(b))


def pick_league(comp_name: str, comp_country: str, leagues: list[dict]) -> dict | None:
    """A liga da PitchAPI de uma competição nossa: mesmo país e o nome de um contido no do outro (sem espaços nem
    acentos: "Serie A" ⊂ "Brasileirão Série A", "La Liga" = "LaLiga"). Ignora feminino, base e copas; entre
    várias, a de nome mais parecido em tamanho."""
    codes = COUNTRY.get((comp_country or "").strip().lower(), set())
    mine = compact(comp_name)
    found = []
    for lg in leagues:
        cc = (lg.get("country_code") or "").upper()
        name = compact(lg.get("name"))
        if not mine or not name or cc not in codes or any(w in name for w in NOT_MAIN):
            continue
        if mine in name or name in mine:
            found.append((abs(len(name) - len(mine)), name, lg))
    found.sort(key=lambda t: (t[0], t[1]))
    return found[0][2] if found else None


def season_of(season_ext: str) -> int | None:
    """'2026' -> 2026; '2025/2026' -> 2025 (a temporada europeia é guardada pelo ano em que começa)."""
    m = re.match(r"^(\d{4})(?:\s*/\s*\d{2,4})?$", (season_ext or "").strip())
    return int(m.group(1)) if m else None


def _day(text: str | None) -> date | None:
    try:
        return date.fromisoformat((text or "")[:10])
    except ValueError:
        return None


def match_fixtures(pitch: list[dict], ours: list[tuple], team_map: dict[str, int] | None = None) -> dict[str, int]:
    """Casa partidas da PitchAPI com as nossas. pitch: [{id, date, home_team{id,name}, away_team, score_home,
    score_away}]; ours: [(fixture_id, dia, mandante_id, mandante, visitante_id, visitante, gols_m, gols_v)].
    1ª passada: data ±1 dia, nota = nomes (0-1 cada) + 1 se o placar bate; aceita a melhor se ≥ 1,5 e única.
    Os times casados viram um mapa (voto da maioria) e a 2ª passada casa o resto pelos dois times, data ±3 dias.
    Devolve {id da partida PitchAPI: fixture_id}."""
    by_day: dict[date, list[tuple]] = defaultdict(list)
    for f in ours:
        if f[1]:
            by_day[f[1]].append(f)
    out: dict[str, int] = {}
    used: set[int] = set()
    votes: dict[str, Counter] = defaultdict(Counter)

    def near(d: date, days: int) -> list[tuple]:
        return [f for k in range(-days, days + 1) for f in by_day.get(d + timedelta(days=k), [])]

    for m in pitch:
        d = _day(m.get("date"))
        if not d:
            continue
        h, a = m.get("home_team") or {}, m.get("away_team") or {}
        scored = []
        for f in near(d, 1):
            s = team_sim(h.get("name"), f[3]) + team_sim(a.get("name"), f[5])
            if m.get("score_home") is not None and (m.get("score_home"), m.get("score_away")) == (f[6], f[7]):
                s += 1
            scored.append((s, f))
        scored.sort(key=lambda t: -t[0])
        if scored and scored[0][0] >= 1.5 and (len(scored) == 1 or scored[1][0] < scored[0][0] - 0.25):
            f = scored[0][1]
            if f[0] not in used:
                out[m["id"]], used = f[0], used | {f[0]}
                votes[h.get("id")][f[2]] += 1
                votes[a.get("id")][f[4]] += 1
    tm = dict(team_map or {})
    for ext, c in votes.items():
        if ext and ext not in tm:
            (best, n), *rest = c.most_common(2) + [(None, 0)]
            if n >= 2 and n > rest[0][1]:
                tm[ext] = best
    for m in pitch:
        if m["id"] in out:
            continue
        d = _day(m.get("date"))
        h, a = (m.get("home_team") or {}).get("id"), (m.get("away_team") or {}).get("id")
        if not d or tm.get(h) is None or tm.get(a) is None:
            continue
        cand = [f for f in near(d, 3) if f[2] == tm[h] and f[4] == tm[a] and f[0] not in used]
        if len(cand) == 1:
            out[m["id"]] = cand[0][0]
            used.add(cand[0][0])
    return out


def match_players(theirs: list[dict], ours: list[tuple], known: dict[str, int]) -> dict[str, tuple[int, bool]]:
    """Jogadores de um time num jogo. theirs: [{id, name, minutes}]; ours: [(player_id, nomes, minutos)], com
    nomes = palavras de nome + primeiro nome + sobrenome. known: vínculos já guardados. Pelo nome: maior nota
    primeiro, ≥ NAME_MIN, desempate pelos minutos. No fim, um só de cada lado com os mesmos minutos (±2) também
    casa. Devolve {id PitchAPI: (player_id, casou pelo nome)}."""
    ids = {o[0] for o in ours}
    out: dict[str, tuple[int, bool]] = {}
    taken: set[int] = set()
    for t in theirs:
        pid = known.get(t["id"])
        if pid in ids and pid not in taken:
            out[t["id"]] = (pid, True)
            taken.add(pid)
    pairs = []
    for t in theirs:
        if t["id"] in out:
            continue
        tw = words(t.get("name"))
        for pid, ow, mins in ours:
            if pid in taken:
                continue
            s = name_score(tw, ow)
            if s >= NAME_MIN:
                pairs.append((s, -abs((t.get("minutes") or 0) - (mins or 0)), t["id"], pid))
    pairs.sort(reverse=True)
    for s, gap, tid, pid in pairs:
        if tid in out or pid in taken:
            continue
        # empate exato (nome e minutos) com outro dos nossos: melhor sem vínculo
        if any(p[2] == tid and p[3] != pid and p[3] not in taken and p[:2] == (s, gap) for p in pairs):
            continue
        out[tid] = (pid, True)
        taken.add(pid)
    left_t = [t for t in theirs if t["id"] not in out and (t.get("minutes") or 0) > 0]
    left_o = [o for o in ours if o[0] not in taken and (o[2] or 0) > 0]
    if len(left_t) == 1 and len(left_o) == 1 and abs((left_t[0].get("minutes") or 0) - (left_o[0][2] or 0)) <= 2:
        out[left_t[0]["id"]] = (left_o[0][0], False)
    return out


# ---------------------------------------------------------------- carga

def _num(x: Any) -> float | None:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def _int(x: Any) -> int | None:
    v = _num(x)
    return int(round(v)) if v is not None else None


def advanced_row(s: dict) -> dict:
    """Uma linha de /advanced/players nas colunas de core.player_match_advanced."""
    pv = s.get("possession_value") or {}
    pa, ca = s.get("passing") or {}, s.get("carrying") or {}
    cr, de = s.get("creation") or {}, s.get("defending") or {}
    return {
        "minutes": _int(s.get("minutes_played")) or 0, "actions": _int(s.get("actions")),
        "passes": _int(pa.get("passes")), "prog_passes": _int(pa.get("progressive_passes")),
        "passes_box": _int(pa.get("passes_into_box")), "through_balls": _int(pa.get("through_balls")),
        "crosses": _int(pa.get("crosses")), "carries": _int(ca.get("carries")),
        "prog_carries": _int(ca.get("progressive_carries")), "carries_final3": _int(ca.get("carries_into_final_third")),
        "carries_box": _int(ca.get("carries_into_box")), "take_ons": _int(ca.get("take_ons")),
        "take_ons_won": _int(ca.get("take_ons_won")), "sca": _int(cr.get("sca")), "gca": _int(cr.get("gca")),
        "xag": _num(cr.get("xag")), "xg_chain": _num(cr.get("xg_chain")), "xg_buildup": _num(cr.get("xg_buildup")),
        "tackles": _int(de.get("tackles")), "interceptions": _int(de.get("interceptions")),
        "clearances": _int(de.get("clearances")), "aerials": _int(de.get("aerials")),
        "aerials_won": _int(de.get("aerials_won")), "xt": _num(pv.get("xt_total")), "vaep": _num(pv.get("vaep_total")),
    }


ADV_COLS = list(advanced_row({}).keys())


def _raw(conn: psycopg.Connection, endpoint: str, params: dict, payload: Any) -> None:
    import hashlib
    body = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    conn.execute(
        """INSERT INTO raw.api_response (source, endpoint, params, page, payload, payload_hash)
           VALUES (%s, %s, %s, 1, %s, %s) ON CONFLICT DO NOTHING""",
        (SOURCE, endpoint, json.dumps(params), body, hashlib.sha256(body.encode()).hexdigest()))


def _current(season: int, comp_seasons: list[int]) -> bool:
    return season == max(comp_seasons)


def sync_leagues(conn: psycopg.Connection, api: PitchApi) -> dict[int, dict]:
    """{competition_id: liga da PitchAPI} para as competições que temos."""
    data = api.get("/leagues")
    leagues = data.get("leagues", []) if isinstance(data, dict) else []
    with conn.transaction():
        _raw(conn, "leagues", {}, data)
    manual = json.loads((conn.execute("SELECT value FROM etl.setting WHERE key = 'pitchapi_leagues'").fetchone()
                         or ["{}"])[0] or "{}")
    by_id = {lg.get("id"): lg for lg in leagues}
    out = {}
    for comp_id, name, country, api_id in conn.execute(
            """SELECT c.competition_id, c.name, c.country, x.external_id
               FROM core.competition c
               LEFT JOIN core.external_id x ON x.source = 'api_football' AND x.entity = 'competition'
                                           AND x.internal_id = c.competition_id
               WHERE EXISTS (SELECT 1 FROM core.fixture f WHERE f.competition_id = c.competition_id)"""):
        lg = by_id.get(manual.get(str(api_id))) if api_id and manual.get(str(api_id)) else pick_league(name, country, leagues)
        if lg:
            out[comp_id] = lg
            log.info("PitchAPI: %s (%s) = %s [%s]", name, country, lg.get("name"), lg.get("id"))
        else:
            log.warning("PitchAPI: sem liga para %s (%s)", name, country)
    with conn.transaction():
        for comp_id, lg in out.items():
            conn.execute("""INSERT INTO core.external_id (source, entity, external_id, internal_id)
                            VALUES (%s, 'competition', %s, %s) ON CONFLICT DO NOTHING""", (SOURCE, lg["id"], comp_id))
    return out


def sync_matches(conn: psycopg.Connection, api: PitchApi, comp_id: int, league: dict) -> dict:
    """Partidas jogadas das temporadas que temos dessa competição e o casamento com as nossas."""
    ours_seasons = [r[0] for r in conn.execute(
        "SELECT DISTINCT season FROM core.fixture WHERE competition_id = %s ORDER BY 1", (comp_id,))]
    done = {r[0]: r[1] for r in conn.execute(
        "SELECT season_ext, status FROM core.pitch_league_season WHERE league_ext = %s", (league["id"],))}
    res = {"seasons": 0, "matches": 0, "linked": 0, "plan": 0}
    # sem a lista de temporadas, pede a mais recente (a PitchAPI diz qual é na resposta)
    for s_ext in league.get("seasons") or [None]:
        season = season_of(s_ext) if s_ext else None
        if s_ext and (season not in ours_seasons
                      or done.get(s_ext) in ("ok", "plan") and not _current(season, ours_seasons)):
            continue
        try:
            data = api.get(f"/leagues/{league['id']}/matches", season=s_ext, status="played")
            if not s_ext:
                s_ext = str(((data or {}).get("league") or {}).get("season") or "")
                season = season_of(s_ext)
                if season not in ours_seasons:
                    continue
        except PitchError as e:
            if not s_ext:
                log.warning("PitchAPI %s: %s", league.get("name"), e)
                continue
            if isinstance(e, Budget):
                raise
            status = "plan" if e.code in ("PLAN_UPGRADE_REQUIRED", "SUBSCRIPTION_SUSPENDED") or e.status == 403 else "error"
            res["plan"] += status == "plan"
            log.warning("PitchAPI %s %s: %s", league.get("name"), s_ext, e)
            with conn.transaction():
                conn.execute("""INSERT INTO core.pitch_league_season (league_ext, season_ext, competition_id, season, status)
                                VALUES (%s, %s, %s, %s, %s)
                                ON CONFLICT (league_ext, season_ext) DO UPDATE SET status = excluded.status,
                                    fetched_at = now()""", (league["id"], s_ext, comp_id, season, status))
            continue
        matches = data.get("matches", []) if isinstance(data, dict) else []
        ours = conn.execute(
            """SELECT f.fixture_id, (f.kickoff AT TIME ZONE 'UTC')::date, f.home_team_id, th.name, f.away_team_id,
                      ta.name, f.home_goals, f.away_goals
               FROM core.fixture f
               JOIN core.team th ON th.team_id = f.home_team_id JOIN core.team ta ON ta.team_id = f.away_team_id
               WHERE f.competition_id = %s AND f.season = %s""", (comp_id, season)).fetchall()
        team_map = {r[0]: r[1] for r in conn.execute(
            "SELECT external_id, internal_id FROM core.external_id WHERE source = %s AND entity = 'team'", (SOURCE,))}
        prev = {r[0]: r[1] for r in conn.execute(
            "SELECT match_ext, fixture_id FROM core.pitch_match WHERE competition_id = %s AND season = %s AND fixture_id IS NOT NULL",
            (comp_id, season))}
        linked = match_fixtures([m for m in matches if m.get("id") not in prev], ours, team_map)
        linked.update(prev)
        with conn.transaction():
            _raw(conn, "league_matches", {"league": league["id"], "season": s_ext}, data)
            for m in matches:
                h, a = m.get("home_team") or {}, m.get("away_team") or {}
                conn.execute(
                    """INSERT INTO core.pitch_match (match_ext, league_ext, competition_id, season, match_date, home_ext,
                                                     home_name, away_ext, away_name, score_home, score_away, fixture_id)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (match_ext) DO UPDATE SET match_date = excluded.match_date,
                           score_home = excluded.score_home, score_away = excluded.score_away,
                           fixture_id = coalesce(core.pitch_match.fixture_id, excluded.fixture_id)""",
                    (m["id"], league["id"], comp_id, season, _day(m.get("date")), h.get("id"), h.get("name"),
                     a.get("id"), a.get("name"), m.get("score_home"), m.get("score_away"), linked.get(m["id"])))
            # times: o mandante e o visitante de cada partida casada
            for ext, tid in _team_votes(matches, linked, ours).items():
                conn.execute("""INSERT INTO core.external_id (source, entity, external_id, internal_id)
                                VALUES (%s, 'team', %s, %s) ON CONFLICT DO NOTHING""", (SOURCE, ext, tid))
            conn.execute("""INSERT INTO core.pitch_league_season (league_ext, season_ext, competition_id, season, status, matches)
                            VALUES (%s, %s, %s, %s, 'ok', %s)
                            ON CONFLICT (league_ext, season_ext) DO UPDATE SET status = 'ok', matches = excluded.matches,
                                fetched_at = now()""", (league["id"], s_ext, comp_id, season, len(matches)))
        res["seasons"] += 1
        res["matches"] += len(matches)
        res["linked"] += sum(1 for m in matches if m.get("id") in linked)
        log.info("PitchAPI %s %s: %s partidas, %s casadas", league.get("name"), s_ext, len(matches),
                 sum(1 for m in matches if m.get("id") in linked))
    return res


def _team_votes(matches: list[dict], linked: dict[str, int], ours: list[tuple]) -> dict[str, int]:
    fx = {f[0]: f for f in ours}
    votes: dict[str, Counter] = defaultdict(Counter)
    for m in matches:
        f = fx.get(linked.get(m.get("id")))
        if f:
            votes[(m.get("home_team") or {}).get("id")][f[2]] += 1
            votes[(m.get("away_team") or {}).get("id")][f[4]] += 1
    out = {}
    for ext, c in votes.items():
        best = c.most_common(2)
        if ext and best[0][1] >= 2 and (len(best) == 1 or best[0][1] > 2 * best[1][1]):
            out[ext] = best[0][0]
    return out


def sync_advanced(conn: psycopg.Connection, api: PitchApi) -> dict:
    """/advanced/players das partidas casadas que ainda não têm (as mais recentes primeiro)."""
    todo = conn.execute(
        """SELECT pm.match_ext, pm.fixture_id, pm.home_ext, pm.away_ext, f.home_team_id, f.away_team_id
           FROM core.pitch_match pm JOIN core.fixture f USING (fixture_id)
           WHERE pm.adv_status IS NULL OR pm.adv_status = 'error'
              OR (pm.adv_status = 'unavailable' AND pm.match_date >= current_date - %s
                  AND pm.adv_fetched_at < now() - interval '20 hours')
           ORDER BY pm.match_date DESC NULLS LAST""", (RETRY_DAYS,)).fetchall()
    res = {"pending": len(todo), "fetched": 0, "unavailable": 0, "rows": 0, "players": 0, "unmatched": 0}
    known = {r[0]: r[1] for r in conn.execute(
        "SELECT external_id, internal_id FROM core.external_id WHERE source = %s AND entity = 'player'", (SOURCE,))}
    for match_ext, fixture_id, home_ext, away_ext, home_id, away_id in todo:
        try:
            data = api.get(f"/matches/{match_ext}/advanced/players")
        except Budget:
            break
        except PitchError as e:
            status = ("unavailable" if e.code in ("ANALYTICS_UNAVAILABLE", "RESOURCE_NOT_FOUND") or e.status == 404
                      else "plan" if e.code == "PLAN_UPGRADE_REQUIRED" else "error")
            res["unavailable"] += status == "unavailable"
            if status == "error":
                log.warning("PitchAPI %s: %s", match_ext, e)
            with conn.transaction():
                conn.execute("UPDATE core.pitch_match SET adv_status = %s, adv_fetched_at = now() WHERE match_ext = %s",
                             (status, match_ext))
            continue
        res["fetched"] += 1
        players = data.get("players", []) if isinstance(data, dict) else []
        ours = defaultdict(list)
        for pid, team_id, mins, name, first, last in conn.execute(
                """SELECT ms.player_id, ms.team_id, ms.minutes, p.name, p.first_name, p.last_name
                   FROM core.player_match_stats ms JOIN core.player p USING (player_id)
                   WHERE ms.fixture_id = %s""", (fixture_id,)):
            ours[team_id].append((pid, words(name) | words(first) | words(last), mins))
        side = {home_ext: home_id, away_ext: away_id}
        rows, new_links = [], []
        for team_ext in {s.get("team_id") for s in players}:
            team_id = side.get(team_ext)
            mine = [s for s in players if s.get("team_id") == team_ext]
            if team_id is None:
                res["unmatched"] += len(mine)
                continue
            theirs = [{"id": (s.get("player") or {}).get("id"), "name": (s.get("player") or {}).get("name"),
                       "minutes": _int(s.get("minutes_played")) or 0} for s in mine]
            got = match_players([t for t in theirs if t["id"]], ours.get(team_id, []), known)
            for s in mine:
                ext = (s.get("player") or {}).get("id")
                if ext not in got:
                    res["unmatched"] += (_int(s.get("minutes_played")) or 0) > 0
                    continue
                pid, by_name = got[ext]
                rows.append((fixture_id, pid, team_id, advanced_row(s)))
                if by_name and known.get(ext) != pid:
                    new_links.append((ext, pid))
        with conn.transaction():
            conn.execute("DELETE FROM core.player_match_advanced WHERE fixture_id = %s", (fixture_id,))
            for fid, pid, tid, r in rows:
                conn.execute(
                    f"""INSERT INTO core.player_match_advanced (fixture_id, player_id, team_id, {", ".join(ADV_COLS)})
                        VALUES (%s, %s, %s, {", ".join(["%s"] * len(ADV_COLS))})
                        ON CONFLICT (fixture_id, player_id) DO NOTHING""",
                    (fid, pid, tid, *[r[c] for c in ADV_COLS]))
            for ext, pid in new_links:
                cur = conn.execute("""INSERT INTO core.external_id (source, entity, external_id, internal_id)
                                      VALUES (%s, 'player', %s, %s) ON CONFLICT DO NOTHING""", (SOURCE, ext, pid))
                if cur.rowcount:
                    known[ext] = pid
            conn.execute("""UPDATE core.pitch_match SET adv_status = 'ok', adv_fetched_at = now(), players_total = %s,
                                   players_matched = %s WHERE match_ext = %s""",
                         (sum(1 for s in players if (_int(s.get("minutes_played")) or 0) > 0), len(rows), match_ext))
        res["rows"] += len(rows)
        res["players"] = len(known)
    return res


def sync(conn: psycopg.Connection, api: PitchApi) -> dict:
    """Ligas -> partidas -> estatísticas avançadas, até o teto de pedidos. O que faltar fica para a próxima rodada."""
    out: dict[str, Any] = {"leagues": 0, "seasons": 0, "matches": 0, "linked": 0, "plan": 0}
    try:
        leagues = sync_leagues(conn, api)
        out["leagues"] = len(leagues)
        for comp_id, lg in leagues.items():
            r = sync_matches(conn, api, comp_id, lg)
            for k in ("seasons", "matches", "linked", "plan"):
                out[k] += r[k]
        out["advanced"] = sync_advanced(conn, api)
    except Budget as e:
        out["stopped"] = str(e)
    out["requests"] = api.requests_used
    out["coverage"] = [
        {"competicao": c, "temporada": s, "partidas": n, "com_analise": ok, "jogadores_casados_pct": pct}
        for c, s, n, ok, pct in conn.execute(
            """SELECT c.name, pm.season, count(*), count(*) FILTER (WHERE adv_status = 'ok'),
                      round(100.0 * sum(players_matched) / nullif(sum(players_total), 0), 1)
               FROM core.pitch_match pm JOIN core.competition c USING (competition_id)
               WHERE pm.fixture_id IS NOT NULL GROUP BY 1, 2 ORDER BY 1, 2""")]
    return out
