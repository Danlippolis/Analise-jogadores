"""Conexão, migrations e gravação no Postgres (Neon)."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Iterable

import psycopg
from psycopg.types.json import Jsonb

log = logging.getLogger(__name__)
def _migrations_dir() -> Path:
    """db/migrations do repositório: pela variável MONEYBALL_MIGRATIONS, pela pasta atual ou ao lado do código."""
    import os
    for cand in (os.environ.get("MONEYBALL_MIGRATIONS"), Path.cwd() / "db" / "migrations",
                 Path(__file__).resolve().parents[2] / "db" / "migrations"):
        if cand and Path(cand).is_dir():
            return Path(cand)
    raise FileNotFoundError("pasta db/migrations não encontrada: rode a partir da raiz do repositório "
                            "ou defina MONEYBALL_MIGRATIONS")


def connect(url: str) -> psycopg.Connection:
    # autocommit: cada `with conn.transaction()` é uma transação de verdade (sem isso o psycopg abre uma
    # transação implícita e os blocos viram savepoints dentro dela, e nada é gravado até o fim).
    # prepare_threshold=None: o pooler do Neon (host com "-pooler") não guarda prepared statements.
    return psycopg.connect(url, autocommit=True, prepare_threshold=None, application_name="moneyball-etl")


# ---------- migrations ----------

def migrate(conn: psycopg.Connection, folder: Path | None = None) -> list[str]:
    """Aplica, em ordem, os .sql de db/migrations ainda não aplicados. Cada arquivo numa transação."""
    folder = folder or _migrations_dir()
    if not any(folder.glob("*.sql")):
        raise FileNotFoundError(f"nenhuma migration em {folder}")
    with conn.transaction():
        conn.execute("""CREATE TABLE IF NOT EXISTS public.schema_migration (
                          version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())""")
    done = {r[0] for r in conn.execute("SELECT version FROM public.schema_migration")}
    applied = []
    for f in sorted(folder.glob("*.sql")):
        if f.name in done:
            continue
        with conn.transaction():
            conn.execute(f.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO public.schema_migration (version) VALUES (%s)", (f.name,))
        log.info("migration aplicada: %s", f.name)
        if f.name == "016_slim.sql":
            compact(conn)
        applied.append(f.name)
    return applied


def compact(conn: psycopg.Connection) -> None:
    """Devolve ao disco o espaço liberado em raw (VACUUM FULL reescreve a tabela; precisa de autocommit)."""
    if conn.autocommit:
        conn.execute("VACUUM FULL raw.api_response")
        log.info("raw.api_response compactada")


TEAM_STATS_FROM_RAW = """
INSERT INTO core.fixture_team_stats (fixture_id, team_id, possession, xg, shots_total, raw_id)
SELECT DISTINCT ON (xf.internal_id, xt.internal_id)
       xf.internal_id, xt.internal_id,
       nullif(replace(st.poss, '%', ''), '')::numeric, nullif(st.xg, '')::numeric, nullif(st.shots, '')::int, r.raw_id
FROM raw.api_response r
CROSS JOIN LATERAL jsonb_array_elements(r.payload -> 'response') it
CROSS JOIN LATERAL jsonb_array_elements(coalesce(it -> 'statistics', '[]')) ts
CROSS JOIN LATERAL (
  SELECT max(s ->> 'value') FILTER (WHERE s ->> 'type' = 'Ball Possession') AS poss,
         max(s ->> 'value') FILTER (WHERE s ->> 'type' = 'expected_goals')  AS xg,
         max(s ->> 'value') FILTER (WHERE s ->> 'type' = 'Total Shots')     AS shots
  FROM jsonb_array_elements(coalesce(ts -> 'statistics', '[]')) s) st
JOIN core.external_id xf ON xf.source = r.source AND xf.entity = 'fixture' AND xf.external_id = it -> 'fixture' ->> 'id'
JOIN core.external_id xt ON xt.source = r.source AND xt.entity = 'team' AND xt.external_id = ts -> 'team' ->> 'id'
WHERE r.source = 'api_football' AND r.endpoint = 'fixtures' AND r.params ? 'ids'
  AND NOT EXISTS (SELECT 1 FROM core.fixture_team_stats f WHERE f.raw_id = r.raw_id)
  AND NOT EXISTS (SELECT 1 FROM core.fixture_team_stats f WHERE f.fixture_id = xf.internal_id)
ORDER BY xf.internal_id, xt.internal_id, r.fetched_at DESC
ON CONFLICT DO NOTHING
"""


GOALS_FROM_RAW = """
UPDATE core.fixture f SET home_goals = g.h, away_goals = g.a
FROM (SELECT DISTINCT ON (x.internal_id) x.internal_id AS fid,
             (it -> 'goals' ->> 'home')::int AS h, (it -> 'goals' ->> 'away')::int AS a
      FROM raw.api_response r
      CROSS JOIN LATERAL jsonb_array_elements(r.payload -> 'response') it
      JOIN core.external_id x ON x.source = r.source AND x.entity = 'fixture' AND x.external_id = it -> 'fixture' ->> 'id'
      WHERE r.source = 'api_football' AND r.endpoint = 'fixtures' AND r.params ? 'league'
        AND it -> 'goals' ->> 'home' IS NOT NULL
      ORDER BY x.internal_id, r.fetched_at DESC) g
WHERE f.fixture_id = g.fid AND (f.home_goals IS DISTINCT FROM g.h OR f.away_goals IS DISTINCT FROM g.a)
"""


def load_goals_from_raw(conn: psycopg.Connection) -> int:
    """Placar das partidas, tirado das listas de partidas já guardadas em raw (sem requisição)."""
    with conn.transaction():
        return conn.execute(GOALS_FROM_RAW).rowcount


def load_team_stats_from_raw(conn: psycopg.Connection) -> int:
    """Posse, xG e finalizações de cada time por partida, tirados das respostas de /fixtures?ids= já guardadas
    em raw (a mesma chamada que traz as escalações): não gasta requisição. Só lê as respostas novas."""
    with conn.transaction():
        return conn.execute(TEAM_STATS_FROM_RAW).rowcount


def refresh_mart(conn: psycopg.Connection) -> float:
    """Recalcula o mart: posse por partida (de raw), views materializadas, o K da puxada para a média de cada
    métrica (shrink.py) e o nível das ligas medido com quem trocou de liga (calibrate.py). Se K ou nível mudarem,
    recalcula de novo; depois ajusta os pesos contra resultado (weights.py) e mede se o score prevê o ano seguinte (predict.py). Devolve os segundos gastos."""
    import time
    from .calibrate import calibrate
    from .shrink import fit_shrink
    from .weights import fit_weights
    t = time.monotonic()
    n = load_team_stats_from_raw(conn)
    if n:
        log.info("posse de bola: %s linhas novas (time × partida)", n)
    g = load_goals_from_raw(conn)
    if g:
        log.info("placares: %s partidas atualizadas", g)
    from .bench import fit_bench
    with conn.transaction():
        conn.execute("SELECT mart.refresh()")
    # fator do banco (jogo a jogo): muda o valor tratado que K e nível usam, então recalcula antes deles
    if fit_bench(conn)["changed"]:
        with conn.transaction():
            conn.execute("SELECT mart.refresh()")
    # gols misturados com npxG: o α sai dos gols/xG crus; se mudar, o valor tratado muda e o mart recalcula
    from .xgblend import fit_xg_share
    if fit_xg_share(conn)["changed"]:
        with conn.transaction():
            conn.execute("SELECT mart.refresh()")
    # K e nível usam os números brutos (não dependem um do outro nem dos percentis); os percentis dependem dos dois
    shrink_changed = fit_shrink(conn)["changed"]
    level_changed = calibrate(conn)["changed"]
    if shrink_changed or level_changed:
        with conn.transaction():
            conn.execute("SELECT mart.refresh()")
    if fit_weights(conn)["changed"]:
        with conn.transaction():
            conn.execute("SELECT mart.refresh()")
    # score pela função de cada jogo: usa os números tratados e os pesos já ajustados; predict decide se vale
    from .roles_split import compute as role_split
    role_split(conn)
    from .predict import run as predictive_checks
    with conn.transaction():
        predictive_checks(conn)
    from .value import run as value_for_production
    value_for_production(conn)   # depois das checagens: grava a dele em mart.predictive_check
    from .level import compute as player_level
    player_level(conn)           # nível do jogador: junta temporadas; também grava sua checagem
    from .league_effect import compute as league_effect
    league_effect(conn)          # efeito de liga com controle; não altera γ
    from .team_effect import compute as team_effect
    team_effect(conn)            # força do time por temporada; não altera score nem γ
    from .joint_model import compute as joint_model
    joint_model(conn)            # modelo conjunto; não altera score nem γ
    from .uncertainty import compute as score_interval
    score_interval(conn)         # faixa de 80% do score e do nível
    from .regua import report as world_ruler
    world_ruler(conn)            # diagnóstico da régua mundo; não altera γ
    from .buildup import evaluate as build_up
    build_up(conn)               # construção na PitchAPI: avalia e só liga se o parâmetro mandar
    from .traits import run as player_traits
    player_traits(conn)          # características de jogo (descritivas, fora do score)
    took = time.monotonic() - t
    log.info("mart recalculado em %.1f s", took)
    return took


# ---------- controle de carga ----------

def start_run(conn: psycopg.Connection, job: str, params: dict) -> int:
    with conn.transaction():
        return conn.execute("INSERT INTO etl.load_run (job, params) VALUES (%s, %s) RETURNING run_id",
                            (job, Jsonb(params))).fetchone()[0]


def finish_run(conn: psycopg.Connection, run_id: int, status: str, requests_used: int,
               rows: int, error: str | None = None) -> None:
    with conn.transaction():
        conn.execute("""UPDATE etl.load_run SET finished_at = now(), status = %s, requests_used = %s,
                          rows_upserted = %s, error = %s WHERE run_id = %s""",
                     (status, requests_used, rows, error, run_id))


# ---------- raw ----------

def save_raw(conn: psycopg.Connection, *, source: str, endpoint: str, params: dict, page: int | None,
             payload: Any, payload_hash: str, run_id: int) -> int:
    """Grava a resposta; se a mesma resposta já existe, devolve o raw_id dela."""
    # /fixtures?ids=: as estatísticas de cada jogador por partida ("players") e os lances ("events") são ~85% do
    # tamanho e não são usados; o hash continua sendo o da resposta inteira (016_slim.sql)
    if endpoint == "fixtures" and "ids" in params and isinstance(payload, dict) and isinstance(payload.get("response"), list):
        payload = {**payload, "response": [{k: v for k, v in it.items() if k not in ("players", "events")}
                                           if isinstance(it, dict) else it for it in payload["response"]]}
    row = conn.execute(
        """INSERT INTO raw.api_response (source, endpoint, params, page, payload, payload_hash, run_id)
           VALUES (%s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT (source, endpoint, payload_hash) DO NOTHING
           RETURNING raw_id""",
        (source, endpoint, Jsonb(params), page, Jsonb(payload), payload_hash, run_id)).fetchone()
    if row:
        return row[0]
    return conn.execute("SELECT raw_id FROM raw.api_response WHERE source = %s AND endpoint = %s AND payload_hash = %s",
                        (source, endpoint, payload_hash)).fetchone()[0]


# ---------- dimensões com id interno ----------

_DIM = {
    "competition": ("core.competition", "competition_id", ("name", "country", "kind", "logo_url")),
    "team": ("core.team", "team_id", ("name", "country", "logo_url")),
    "player": ("core.player", "player_id", ("name", "first_name", "last_name", "birth_date", "birth_place",
                                            "birth_country", "nationality", "height_cm", "weight_kg", "photo_url")),
    "fixture": ("core.fixture", "fixture_id", ("competition_id", "season", "kickoff", "status", "round",
                                              "home_team_id", "away_team_id", "home_goals", "away_goals")),
}


def upsert_entity(conn: psycopg.Connection, source: str, entity: str, row: dict) -> int:
    """Acha a entidade pelo id da fonte (core.external_id); atualiza se existe, cria se não. Devolve o id interno.

    Campos None não apagam o que já estava gravado (outra fonte pode ter preenchido).
    """
    table, pk, cols = _DIM[entity]
    ext = row["external_id"]
    found = conn.execute("SELECT internal_id FROM core.external_id WHERE source = %s AND entity = %s AND external_id = %s",
                         (source, entity, ext)).fetchone()
    values = [row.get(c) for c in cols]
    if found:
        sets = ", ".join(f"{c} = COALESCE(%s, {c})" for c in cols)
        conn.execute(f"UPDATE {table} SET {sets}, updated_at = now() WHERE {pk} = %s", (*values, found[0]))
        return found[0]
    placeholders = ", ".join(["%s"] * len(cols))
    new_id = conn.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({placeholders}) RETURNING {pk}",
                          values).fetchone()[0]
    conn.execute("INSERT INTO core.external_id (source, entity, external_id, internal_id) VALUES (%s, %s, %s, %s)",
                 (source, entity, ext, new_id))
    return new_id


def upsert_entities(conn: psycopg.Connection, source: str, entity: str, rows: list[dict]) -> dict[str, int]:
    """Versão em lote de upsert_entity: poucas idas ao banco por página em vez de várias por jogador.

    Devolve {id externo: id interno}. Mesmas regras: None não apaga o que já estava gravado.
    """
    table, pk, cols = _DIM[entity]
    by_ext: dict[str, dict] = {}
    for r in rows:
        by_ext[r["external_id"]] = r  # o mesmo jogador duas vezes na página: fica o último
    if not by_ext:
        return {}
    found = dict(conn.execute(
        "SELECT external_id, internal_id FROM core.external_id WHERE source = %s AND entity = %s AND external_id = ANY(%s)",
        (source, entity, list(by_ext))).fetchall())
    with conn.cursor() as cur:
        if found:
            sets = ", ".join(f"{c} = COALESCE(%s, {c})" for c in cols)
            cur.executemany(f"UPDATE {table} SET {sets}, updated_at = now() WHERE {pk} = %s",
                            [(*[by_ext[e].get(c) for c in cols], i) for e, i in found.items()])
        new = [e for e in by_ext if e not in found]
        if new:
            ph = ", ".join(["%s"] * len(cols))
            cur.executemany(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({ph}) RETURNING {pk}",
                            [[by_ext[e].get(c) for c in cols] for e in new], returning=True)
            ids = []
            while True:
                ids.append(cur.fetchone()[0])
                if not cur.nextset():
                    break
            cur.executemany("INSERT INTO core.external_id (source, entity, external_id, internal_id) VALUES (%s, %s, %s, %s)",
                            [(source, entity, e, i) for e, i in zip(new, ids)])
            found.update(zip(new, ids))
    return found


def upsert_seasons(conn: psycopg.Connection, competition_id: int, seasons: Iterable[dict]) -> int:
    rows = [(competition_id, s["season"], s["start_date"], s["end_date"], s["is_current"]) for s in seasons]
    if not rows:
        return 0
    with conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO core.season (competition_id, season, start_date, end_date, is_current)
               VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (competition_id, season) DO UPDATE
               SET start_date = EXCLUDED.start_date, end_date = EXCLUDED.end_date, is_current = EXCLUDED.is_current""",
            rows)
    return len(rows)


# ---------- fatos ----------

STAT_COLS = ("position", "appearances", "lineups", "minutes", "rating", "captain", "sub_in", "sub_out", "bench",
             "shots_total", "shots_on", "goals", "goals_conceded", "assists", "saves", "passes_total", "passes_key",
             "passes_accuracy_raw", "tackles", "blocks", "interceptions", "duels_total", "duels_won",
             "dribbles_attempts", "dribbles_success", "dribbled_past", "fouls_drawn", "fouls_committed",
             "yellow", "yellow_red", "red", "pen_won", "pen_committed", "pen_scored", "pen_missed", "pen_saved")

_STATS_SQL = (
    "INSERT INTO core.player_season_stats (player_id, team_id, competition_id, season, source, raw_id, "
    + ", ".join(STAT_COLS) + ") VALUES (" + ", ".join(["%s"] * (6 + len(STAT_COLS))) + ") "
    "ON CONFLICT (player_id, team_id, competition_id, season, source) DO UPDATE SET "
    + ", ".join(f"{c} = EXCLUDED.{c}" for c in STAT_COLS)
    + ", raw_id = EXCLUDED.raw_id, loaded_at = now()"
)


def upsert_player_stats(conn: psycopg.Connection, rows: list[tuple[int, int, int, int, str, int, dict]]) -> int:
    """rows: (player_id, team_id, competition_id, season, source, raw_id, stats)."""
    if not rows:
        return 0
    params = [(*key, *(stats.get(c) for c in STAT_COLS)) for (*key, stats) in rows]
    with conn.cursor() as cur:
        cur.executemany(_STATS_SQL, params)
    return len(rows)


_LINEUP_COLS = ("team_id", "starter", "formation", "grid_row", "grid_col", "api_pos", "slot_role", "raw_id")


def upsert_lineups(conn: psycopg.Connection, rows: list[dict]) -> int:
    """rows: dicts com fixture_id, player_id e as colunas de _LINEUP_COLS."""
    if not rows:
        return 0
    sql = ("INSERT INTO core.fixture_lineup (fixture_id, player_id, " + ", ".join(_LINEUP_COLS) + ") VALUES ("
           + ", ".join(["%s"] * (2 + len(_LINEUP_COLS))) + ") ON CONFLICT (fixture_id, player_id) DO UPDATE SET "
           + ", ".join(f"{c} = EXCLUDED.{c}" for c in _LINEUP_COLS))
    with conn.cursor() as cur:
        cur.executemany(sql, [(r["fixture_id"], r["player_id"], *(r.get(c) for c in _LINEUP_COLS)) for r in rows])
    return len(rows)


def mark_lineup_attempts(conn: psycopg.Connection, marks: list[tuple[int, bool]]) -> None:
    """marks: (fixture_id, veio escalação?)."""
    if not marks:
        return
    with conn.cursor() as cur:
        cur.executemany("""UPDATE core.fixture SET lineup_attempts = lineup_attempts + 1,
                             lineups_loaded_at = CASE WHEN %s THEN now() ELSE lineups_loaded_at END
                           WHERE fixture_id = %s""", [(loaded, fid) for fid, loaded in marks])


_MATCH_COLS = ("team_id", "minutes", "rating", "substitute", "captain", "goals", "assists", "conceded", "saves", "shots",
               "shots_on", "passes", "key_passes", "tackles", "blocks", "interceptions", "duels", "duels_won",
               "dribbles", "dribbles_won", "fouls_drawn", "fouls_committed", "yellow", "red", "pen_scored")


def upsert_match_stats(conn: psycopg.Connection, rows: list[dict]) -> int:
    """rows: dicts com fixture_id, player_id e as colunas de _MATCH_COLS (estatística do jogador na partida)."""
    if not rows:
        return 0
    sql = ("INSERT INTO core.player_match_stats (fixture_id, player_id, " + ", ".join(_MATCH_COLS) + ") VALUES ("
           + ", ".join(["%s"] * (2 + len(_MATCH_COLS))) + ") ON CONFLICT (fixture_id, player_id) DO UPDATE SET "
           + ", ".join(f"{c} = EXCLUDED.{c}" for c in _MATCH_COLS))
    with conn.cursor() as cur:
        cur.executemany(sql, [(r["fixture_id"], r["player_id"], *(r.get(c) for c in _MATCH_COLS)) for r in rows])
    return len(rows)


def replace_goals(conn: psycopg.Connection, goals: dict[int, list[dict]]) -> None:
    """goals: {fixture_id: [gols com seq, minute, extra, team_id, own_goal, penalty]} (troca os da partida)."""
    if not goals:
        return
    with conn.cursor() as cur:
        cur.execute("DELETE FROM core.fixture_goal WHERE fixture_id = ANY(%s)", (list(goals),))
        cur.executemany("""INSERT INTO core.fixture_goal (fixture_id, seq, minute, extra, team_id, own_goal, penalty)
                           VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                        [(fid, g["seq"], g["minute"], g["extra"], g.get("team_id"), g["own_goal"], g["penalty"])
                         for fid, gs in goals.items() for g in gs])


def mark_match_attempts(conn: psycopg.Connection, marks: list[tuple[int, bool]]) -> None:
    """marks: (fixture_id, vieram as estatísticas por jogador?)."""
    if not marks:
        return
    with conn.cursor() as cur:
        cur.executemany("""UPDATE core.fixture SET match_stats_attempts = match_stats_attempts + 1,
                             match_stats_loaded_at = CASE WHEN %s THEN now() ELSE match_stats_loaded_at END
                           WHERE fixture_id = %s""", [(loaded, fid) for fid, loaded in marks])
