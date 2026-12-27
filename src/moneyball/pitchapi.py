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

4. Depois da análise das partidas novas: GET /matches/{id}/shots (xG e xGOT de cada chute, com o goleiro), a
   análise das partidas baixadas antes da segunda leva de novo (campos novos: bola parada, perdas, VAEP, goleiro) e
   GET /matches/{id}/advanced (posse, PPDA, field tilt do time). As respostas por partida ficam em raw.api_response.
   GET /matches/{id}/players (vezes driblado e falhas graves): só os campos usados, sem a resposta (é grande).
   Endpoint que o plano recusa logo de saída (PLAN_STOP vezes seguidas) fica parado por BLOCK_DAYS dias.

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
MAX_PAUSE = 120         # Retry-After maior que isto (s) não é o limite por minuto, é a cota do dia: para a rodada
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
CUP_WORDS = {"cup", "copa", "coppa", "coupe"}
CLUB_STOP = {"fc", "ec", "sc", "ac", "cf", "afc", "cd", "ud", "sd", "ca", "se", "club", "clube", "de", "da", "do",
             "esporte", "futebol", "football", "calcio", "sport", "sporting", "rj", "sp", "mg", "pr", "rs", "ba"}


class PitchError(RuntimeError):
    def __init__(self, message: str, code: str | None = None, status: int | None = None):
        super().__init__(message)
        self.code, self.status = code, status


class Budget(PitchError):
    """Acabou o teto de pedidos desta rodada ou a cota do dia."""


@dataclass
class PitchApi:
    key: str
    max_requests: int = 5000
    min_interval: float = 0.11      # 600 pedidos/min no plano grátis
    timeout: float = 30.0
    requests_used: int = 0
    transport: httpx.BaseTransport | None = field(default=None, repr=False)   # para testes
    _over: str | None = field(default=None, repr=False)     # cota do dia esgotada: nenhum pedido a mais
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
        if self._over:
            raise Budget(self._over)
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
                if r.status_code == 429 and pause > MAX_PAUSE:
                    self._over = f"cota do dia esgotada, volta em {pause / 3600:.1f} h"
                    log.warning("PitchAPI: %s; o que falta fica para a próxima rodada", self._over)
                    raise Budget(self._over)
                log.warning("%s: HTTP %s, espera %.0f s", path, r.status_code, pause)
                time.sleep(min(pause, MAX_PAUSE))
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


def pick_league(comp_name: str, comp_country: str, leagues: list[dict], cup: bool = False) -> dict | None:
    """A liga da PitchAPI de uma competição nossa: mesmo país e o nome de um contido no do outro (sem espaços nem
    acentos: "Serie A" ⊂ "Brasileirão Série A", "La Liga" = "LaLiga"). Ignora feminino, base e copas; entre
    várias, a de nome mais parecido em tamanho. cup: a competição nossa é uma copa, então nome de copa vale."""
    codes = COUNTRY.get((comp_country or "").strip().lower(), set())
    mine = compact(comp_name)
    skip = [w for w in NOT_MAIN if not (cup and w in CUP_WORDS)]
    found = []
    for lg in leagues:
        cc = (lg.get("country_code") or "").upper()
        name = compact(lg.get("name"))
        if not mine or not name or cc not in codes or any(w in name for w in skip):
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
    gk = s.get("goalkeeping") or {}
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
        # segunda leva (030)
        "sca_dead": _int((cr.get("sca_breakdown") or {}).get("pass_dead")) or 0,
        "miscontrols": _int(ca.get("miscontrols")), "dispossessed": _int(ca.get("dispossessed")),
        "vaep_off": _num(pv.get("vaep_offensive")), "vaep_def": _num(pv.get("vaep_defensive")),
        "prog_pass_dist": _num(pa.get("progressive_pass_distance")),
        "prog_carry_dist": _num(ca.get("progressive_carry_distance")),
        "gk_claims": _int(gk.get("claims")), "gk_claims_won": _int(gk.get("claims_won")),
        "gk_sweeper": _int(gk.get("sweeper_actions")), "gk_distributions": _int(gk.get("distributions")),
        "gk_launches": _int(gk.get("launches")), "gk_dist_acc": _num(gk.get("distribution_accuracy")),
    }


def shot_row(s: dict) -> dict:
    """Uma finalização de /matches/{id}/shots. Gol: event_type ou shot_type 'goal'; pênalti: 'penalty' na
    situação ou no tipo (o texto exato de cada campo fica guardado, para conferir)."""
    ev, st, sit = (s.get("event_type") or ""), (s.get("shot_type") or ""), (s.get("situation") or "")
    return {
        "shot_ext": str(s.get("id")), "player_ext": (s.get("player") or {}).get("id"),
        "keeper_ext": (s.get("keeper") or {}).get("id"), "minute": _int(s.get("minute")),
        "xg": _num(s.get("expected_goals")), "xgot": _num(s.get("expected_goals_on_target")),
        "on_target": bool(s.get("is_on_target")), "inside_box": bool(s.get("is_inside_box")),
        "blocked": bool(s.get("is_blocked")), "own_goal": bool(s.get("is_own_goal")),
        "goal": ev.lower() == "goal" or st.lower() == "goal",
        "penalty": "penalty" in sit.lower() or "penalty" in st.lower(),
        "situation": sit or None, "shot_type": st or None, "event_type": ev or None,
    }


def detail_row(stats: Any) -> dict[str, float]:
    """{chave: valor} da linha de /matches/{id}/players: grupos, cada um com {rótulo: {key, stat: {value}}}."""
    out: dict[str, float] = {}
    for g in stats if isinstance(stats, list) else [stats or {}]:
        for e in (g.get("stats") or {}).values():
            v = _num(((e or {}).get("stat") or {}).get("value"))
            if e and e.get("key") and v is not None:
                out[e["key"]] = v
    return out


# coluna de core.player_match_detail -> chave da PitchAPI (a chave só vem quando o número não é zero, menos dribbled_past)
DETAIL = {"dribbled_past": "dribbled_past", "errors_goal": "errors_led_to_goal", "pens_conceded": "conceded_penalties",
          "own_goals": "owngoal"}
# campos das características de jogo -> (chave, chave que prova que a partida traz o campo): sem a prova fica NULL
DETAIL_STYLE = {"offsides": ("Offsides", "touches_opp_box"), "touches_box": ("touches_opp_box", "touches_opp_box"),
                "long_balls": ("long_balls_accurate", "long_balls_accurate")}


def team_row(t: dict) -> dict:
    """Um time de /matches/{id}/advanced."""
    de, te, tp = t.get("defending") or {}, t.get("territory") or {}, t.get("tempo") or {}
    return {
        "possession": _num(te.get("possession_pct")), "field_tilt": _num(te.get("field_tilt")), "ppda": _num(de.get("ppda")),
        "high_turnovers": _int(de.get("high_turnovers")), "counterpress_regains": _int(de.get("counterpress_regains_5s")),
        "final_third_entries": _int(te.get("final_third_entries")), "box_entries": _int(te.get("box_entries")),
        "avg_def_x": _num(de.get("avg_defensive_action_x")), "passes_per_sequence": _num(tp.get("passes_per_sequence")),
        "direct_speed": _num(tp.get("direct_speed")), "xt": _num((t.get("possession_value") or {}).get("xt_total")),
    }


ADV_COLS = list(advanced_row({}).keys())
SHOT_COLS = [c for c in shot_row({}) if c != "shot_ext"]
TEAM_COLS = list(team_row({}).keys())
PLAN_STOP = 5      # tantas recusas de plano seguidas, sem nenhum sucesso, param o endpoint por BLOCK_DAYS
BLOCK_DAYS = 7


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
    for comp_id, name, country, api_id, cup in conn.execute(
            """SELECT c.competition_id, c.name, c.country, x.external_id, c.kind = 'Cup'
               FROM core.competition c
               LEFT JOIN core.external_id x ON x.source = 'api_football' AND x.entity = 'competition'
                                           AND x.internal_id = c.competition_id
               WHERE EXISTS (SELECT 1 FROM core.fixture f WHERE f.competition_id = c.competition_id)"""):
        lg = by_id.get(manual.get(str(api_id))) if api_id and manual.get(str(api_id)) else pick_league(name, country, leagues, bool(cup))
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


def sync_advanced(conn: psycopg.Connection, api: PitchApi, refetch: bool = False) -> dict:
    """/advanced/players das partidas casadas que ainda não têm (as mais recentes primeiro). refetch: as baixadas
    antes da segunda leva (adv_version 1), para os campos novos. A resposta inteira fica em raw.api_response."""
    where = ("pm.adv_status = 'ok' AND pm.adv_version < 2" if refetch else
             """pm.adv_status IS NULL OR pm.adv_status = 'error'
              OR (pm.adv_status = 'unavailable' AND pm.match_date >= current_date - %(days)s
                  AND pm.adv_fetched_at < now() - interval '20 hours')""")
    todo = conn.execute(
        f"""SELECT pm.match_ext, pm.fixture_id, pm.home_ext, pm.away_ext, f.home_team_id, f.away_team_id
           FROM core.pitch_match pm JOIN core.fixture f USING (fixture_id)
           WHERE {where}
           ORDER BY pm.match_date DESC NULLS LAST""", {"days": RETRY_DAYS}).fetchall()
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
            _raw(conn, "advanced_players", {"match": match_ext}, data)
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
            conn.execute("""UPDATE core.pitch_match SET adv_status = 'ok', adv_version = 2, adv_fetched_at = now(), players_total = %s,
                                   players_matched = %s WHERE match_ext = %s""",
                         (sum(1 for s in players if (_int(s.get("minutes_played")) or 0) > 0), len(rows), match_ext))
        res["rows"] += len(rows)
        res["players"] = len(known)
    return res


def _blocked(conn: psycopg.Connection) -> dict:
    row = conn.execute("SELECT value FROM etl.setting WHERE key = 'pitchapi_blocked'").fetchone()
    return json.loads(row[0]) if row and row[0] else {}


def _block(conn: psycopg.Connection, endpoint: str) -> None:
    b = _blocked(conn)
    b[endpoint] = date.today().isoformat()
    with conn.transaction():
        conn.execute("""INSERT INTO etl.setting (key, value, note) VALUES ('pitchapi_blocked', %s,
                            'endpoint da PitchAPI fora do plano: data em que parou (tenta de novo depois de 7 dias)')
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""", (json.dumps(b),))


def _per_match(conn: psycopg.Connection, api: PitchApi, kind: str, path: str, store, raw: bool = True) -> dict:
    """Um endpoint por partida (shots, advanced de time) para as partidas com análise por jogador, as mais recentes
    primeiro. store(conn, partida, dados) grava. Recusa de plano logo de saída para o endpoint por BLOCK_DAYS."""
    since = _blocked(conn).get(kind)
    if since and date.fromisoformat(since) > date.today() - timedelta(days=BLOCK_DAYS):
        return {"blocked_since": since}
    todo = conn.execute(
        f"""SELECT pm.match_ext, pm.fixture_id, pm.home_ext, pm.away_ext, f.home_team_id, f.away_team_id
            FROM core.pitch_match pm JOIN core.fixture f USING (fixture_id)
            WHERE pm.adv_status = 'ok' AND (pm.{kind}_status IS NULL OR pm.{kind}_status = 'error'
               OR (pm.{kind}_status = 'unavailable' AND pm.match_date >= current_date - %s
                   AND pm.{kind}_fetched_at < now() - interval '20 hours'))
            ORDER BY pm.match_date DESC NULLS LAST""", (RETRY_DAYS,)).fetchall()
    res = {"pending": len(todo), "fetched": 0, "unavailable": 0, "rows": 0}
    plan_run = 0
    for m in todo:
        try:
            data = api.get(path.format(m[0]))
        except Budget:
            break
        except PitchError as e:
            if e.code == "PLAN_UPGRADE_REQUIRED" or e.status == 403:
                plan_run += 1
                if res["fetched"] == 0 and plan_run >= PLAN_STOP:
                    _block(conn, kind)
                    res["blocked_since"] = date.today().isoformat()
                    log.warning("PitchAPI %s: fora do plano (%s)", kind, e)
                    break
                continue
            status = "unavailable" if e.code in ("ANALYTICS_UNAVAILABLE", "RESOURCE_NOT_FOUND") or e.status == 404 else "error"
            res["unavailable"] += status == "unavailable"
            with conn.transaction():
                conn.execute(f"UPDATE core.pitch_match SET {kind}_status = %s, {kind}_fetched_at = now() WHERE match_ext = %s",
                             (status, m[0]))
            continue
        plan_run = 0
        res["fetched"] += 1
        with conn.transaction():
            if raw:
                _raw(conn, kind, {"match": m[0]}, data)
            res["rows"] += store(conn, m, data)
            conn.execute(f"UPDATE core.pitch_match SET {kind}_status = 'ok', {kind}_fetched_at = now() WHERE match_ext = %s",
                         (m[0],))
    return res


def _linked_players(conn: psycopg.Connection, fixture_id: int) -> dict[str, int]:
    """Jogador da PitchAPI -> nosso, entre os que têm análise nesta partida."""
    return dict(conn.execute(
        """SELECT x.external_id, x.internal_id FROM core.external_id x
           JOIN core.player_match_advanced a ON a.player_id = x.internal_id AND a.fixture_id = %s
           WHERE x.source = %s AND x.entity = 'player'""", (fixture_id, SOURCE)).fetchall())


def _store_shots(conn: psycopg.Connection, m: tuple, data: Any) -> int:
    match_ext, fixture_id, home_ext, away_ext, home_id, away_id = m
    side = {home_ext: home_id, away_ext: away_id}
    known = _linked_players(conn, fixture_id)
    shots = {}
    for per in (data or {}).get("periods") or []:
        for sh in per.get("shots") or []:
            if sh.get("id") is not None:
                shots[str(sh["id"])] = sh
    conn.execute("DELETE FROM core.match_shot WHERE fixture_id = %s", (fixture_id,))
    for sh in shots.values():
        r = shot_row(sh)
        r["team_id"] = side.get(sh.get("team_id"))
        r["player_id"] = known.get(r["player_ext"])
        r["keeper_id"] = known.get(r["keeper_ext"])
        cols = ["team_id", "player_id", "keeper_id", *SHOT_COLS]
        conn.execute(f"""INSERT INTO core.match_shot (fixture_id, shot_ext, {", ".join(cols)})
                         VALUES (%s, %s, {", ".join(["%s"] * len(cols))}) ON CONFLICT DO NOTHING""",
                     (fixture_id, r["shot_ext"], *[r[c] for c in cols]))
    return len(shots)


def _store_detail(conn: psycopg.Connection, m: tuple, data: Any) -> int:
    """Só partidas com a estatística detalhada (alguém com dribbled_past): nelas, chave ausente é zero. Nas outras
    (Série B) nada é gravado, para falta de dado não virar zero falha."""
    fixture_id = m[1]
    lines = [((s.get("player") or {}).get("id"), detail_row(s.get("stats"))) for s in data or []]
    conn.execute("DELETE FROM core.player_match_detail WHERE fixture_id = %s", (fixture_id,))
    if not any(DETAIL["dribbled_past"] in r for _, r in lines):
        return 0
    known = _linked_players(conn, fixture_id)
    has = {k for _, r in lines for k in r}
    cols = [*DETAIL, *DETAIL_STYLE]
    n = 0
    for ext, r in lines:
        if ext in known:
            n += conn.execute(
                f"""INSERT INTO core.player_match_detail (fixture_id, player_id, {", ".join(cols)})
                    VALUES (%s, %s, {", ".join(["%s"] * len(cols))}) ON CONFLICT DO NOTHING""",
                (fixture_id, known[ext], *[int(r.get(k, 0)) for k in DETAIL.values()],
                 *[int(r.get(k, 0)) if proof in has else None for k, proof in DETAIL_STYLE.values()])).rowcount
    return n


def _store_team(conn: psycopg.Connection, m: tuple, data: Any) -> int:
    match_ext, fixture_id, home_ext, away_ext, home_id, away_id = m
    side = {home_ext: home_id, away_ext: away_id}
    n = 0
    for t in (data or {}).get("teams") or []:
        team_id = side.get((t.get("team") or {}).get("id"))
        if team_id is None:
            continue
        r = team_row(t)
        conn.execute(f"""INSERT INTO core.team_match_advanced (fixture_id, team_id, {", ".join(TEAM_COLS)})
                         VALUES (%s, %s, {", ".join(["%s"] * len(TEAM_COLS))})
                         ON CONFLICT (fixture_id, team_id) DO UPDATE SET {", ".join(f"{c} = EXCLUDED.{c}" for c in TEAM_COLS)}""",
                     (fixture_id, team_id, *[r[c] for c in TEAM_COLS]))
        n += 1
    return n


def _exports_once(conn: psycopg.Connection, api: PitchApi) -> None:
    """Uma vez só: quais conjuntos a exportação em lote oferece (fica em etl.setting 'pitchapi_exports')."""
    if conn.execute("SELECT 1 FROM etl.setting WHERE key = 'pitchapi_exports'").fetchone():
        return
    try:
        data = api.get("/exports/datasets")
        val = {"datasets": [{"name": d.get("name"), "description": d.get("description"), "columns": d.get("columns")}
                            for d in (data or {}).get("datasets") or []], "formats": (data or {}).get("formats")}
    except Budget:
        raise
    except PitchError as e:
        val = {"error": str(e), "code": e.code}
    log.info("PitchAPI exportação: %s", json.dumps(val, ensure_ascii=False)[:2000])
    with conn.transaction():
        conn.execute("""INSERT INTO etl.setting (key, value, note) VALUES ('pitchapi_exports', %s,
                            'o que /exports/datasets da PitchAPI ofereceu (consultado uma vez)')
                        ON CONFLICT (key) DO NOTHING""", (json.dumps(val, ensure_ascii=False),))


def _resolve_shots(conn: psycopg.Connection) -> None:
    """Finalização de jogador que ainda não tinha vínculo: casa quando o vínculo aparece."""
    with conn.transaction():
        for col in ("player", "keeper"):
            conn.execute(f"""UPDATE core.match_shot s SET {col}_id = x.internal_id FROM core.external_id x
                             WHERE s.{col}_id IS NULL AND s.{col}_ext IS NOT NULL AND x.source = %s
                               AND x.entity = 'player' AND x.external_id = s.{col}_ext""", (SOURCE,))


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
        _exports_once(conn, api)
        out["advanced"] = sync_advanced(conn, api)
        out["shots"] = _per_match(conn, api, "shots", "/matches/{}/shots", _store_shots)
        out["advanced_v2"] = sync_advanced(conn, api, refetch=True)
        out["team"] = _per_match(conn, api, "team", "/matches/{}/advanced", _store_team)
        out["detail"] = _per_match(conn, api, "detail", "/matches/{}/players", _store_detail, raw=False)
    except Budget as e:
        out["stopped"] = str(e)
    _resolve_shots(conn)
    out["requests"] = api.requests_used
    out["shot_fields"] = {c: [[v, n] for v, n in conn.execute(
        f"SELECT {c}, count(*) FROM core.match_shot GROUP BY 1 ORDER BY 2 DESC LIMIT 8")]
        for c in ("event_type", "shot_type", "situation")}
    out["shots_linked_pct"] = conn.execute(
        "SELECT round(100.0 * count(player_id) / nullif(count(*), 0), 1) FROM core.match_shot WHERE NOT own_goal").fetchone()[0]
    # falhas graves por liga; gols contra ao lado dos que os eventos da API-Football dão nas mesmas partidas (conferência)
    out["faults"] = [
        {"competicao": c, "temporada": s, "partidas": n, "erros_gol": e, "penaltis": p, "gols_contra": o, "gols_contra_api": oa}
        for c, s, n, e, p, o, oa in conn.execute(
            """WITH d AS (SELECT fixture_id, sum(errors_goal) AS e, sum(pens_conceded) AS p, sum(own_goals) AS o
                          FROM core.player_match_detail GROUP BY 1),
                    g AS (SELECT fixture_id, count(*) AS n FROM core.fixture_goal WHERE own_goal GROUP BY 1)
               SELECT c.name, f.season, count(*), sum(d.e)::int, sum(d.p)::int, sum(d.o)::int, coalesce(sum(g.n), 0)::int
               FROM d JOIN core.fixture f USING (fixture_id) JOIN core.competition c USING (competition_id)
               LEFT JOIN g USING (fixture_id) GROUP BY c.competition_id, c.name, f.season ORDER BY 1, 2""")]
    out["coverage"] = [
        {"competicao": c, "temporada": s, "partidas": n, "com_analise": ok, "jogadores_casados_pct": pct,
         "com_finalizacoes": sh, "com_time": tm, "analise_v2": v2}
        for c, s, n, ok, pct, sh, tm, v2 in conn.execute(
            """SELECT c.name, pm.season, count(*), count(*) FILTER (WHERE adv_status = 'ok'),
                      round(100.0 * sum(players_matched) / nullif(sum(players_total), 0), 1),
                      count(*) FILTER (WHERE shots_status = 'ok'), count(*) FILTER (WHERE team_status = 'ok'),
                      count(*) FILTER (WHERE adv_version = 2)
               FROM core.pitch_match pm JOIN core.competition c USING (competition_id)
               WHERE pm.fixture_id IS NOT NULL GROUP BY 1, 2 ORDER BY 1, 2""")]
    return out
