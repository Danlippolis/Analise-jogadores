"""Diagnóstico anual da régua mundo. Não escolhe nem altera γ.

Para cada temporada t, compara o nível mundo de quem trocou de liga com o score na liga nova,
separado por sentido (subiu, desceu, mesmo nível). Quem troca é amostra selecionada: costuma sair
depois de uma temporada acima da média, e a queda seguinte mistura volta à média com liga mais difícil.
"""
from __future__ import annotations

import json
import logging

import psycopg
from psycopg.types.json import Jsonb

log = logging.getLogger(__name__)

GAP = 0.05
REVIEW = 4.0     # pontos de viés médio a partir dos quais o relatório sugere rever γ


def sense(prior_from: float, prior_to: float) -> str:
    if prior_to - prior_from > GAP:
        return "subiu"
    if prior_from - prior_to > GAP:
        return "desceu"
    return "mesmo_nivel"


def suggest(by_sense: dict, gamma: float) -> str:
    """Sugestão de leitura. Não muda γ. γ continua ≥ 0."""
    up = by_sense.get("subiu") or {}
    down = by_sense.get("desceu") or {}
    up_bias = up.get("nivel_menos_mundo")
    down_bias = down.get("nivel_menos_mundo")
    if up_bias is None or down_bias is None or up.get("n", 0) < 30 or down.get("n", 0) < 30:
        return "Poucos pares para ler γ. Manter γ travado em ≥ 0 e repetir na próxima temporada."
    # Quem sobe e chega com nível acima do score mundo seguinte: a liga de origem pode estar pouco descontada (γ baixo).
    # Quem sobe e chega com nível abaixo: o desconto pode estar forte demais (γ alto).
    if up_bias >= REVIEW and down_bias <= -REVIEW:
        return (f"γ = {gamma:g} parece baixo: quem subiu chega com nível acima do score seguinte, "
                "e quem desceu chega abaixo. Rever γ, sem deixar passar de ≥ 0.")
    if up_bias <= -REVIEW and down_bias >= REVIEW:
        return (f"γ = {gamma:g} parece alto: quem subiu chega com nível abaixo do score seguinte. "
                "Rever γ, sem deixar passar de ≥ 0.")
    if abs(up_bias) < REVIEW and abs(down_bias) < REVIEW:
        return f"γ = {gamma:g} não mostra viés grande por sentido. Sem revisão automática."
    return (f"γ = {gamma:g}: os sentidos não apontam o mesmo lado. A seleção de quem troca de liga "
            "pode explicar parte do vão. Rever com essa ressalva, sem mudar γ sozinho.")


def report(conn: psycopg.Connection) -> dict:
    gamma_row = conn.execute("SELECT value FROM etl.setting WHERE key = 'league_shift_gamma'").fetchone()
    gamma = max(0.0, float(gamma_row[0])) if gamma_row else 2.0
    prior = {cid: float(p) for cid, p in conn.execute(
        """SELECT cl.competition_id, coalesce(cs.strength_prior, 1)
           FROM mart.competition_level cl
           LEFT JOIN core.external_id x ON x.source = 'api_football' AND x.entity = 'competition'
                                       AND x.internal_id = cl.competition_id
           LEFT JOIN mart.competition_strength cs ON cs.source = x.source AND cs.external_id = x.external_id""")}
    rows = conn.execute(
        """SELECT lv.player_id, lv.season, lv.competition_id, lv.score_adj::float, lv.minutes_role,
                  nxt.competition_id, ss.score_adj::float, ss.score_own::float, ss.minutes
           FROM mart.player_level lv
           JOIN mart.player_season_score ss0 ON ss0.player_id = lv.player_id AND ss0.season = lv.season
                                            AND ss0.main_competition_id = lv.competition_id
           JOIN mart.player_level nxt ON nxt.player_id = lv.player_id AND nxt.season = lv.season + 1 AND nxt.role = lv.role
           JOIN mart.player_season_score ss ON ss.player_id = lv.player_id AND ss.season = lv.season + 1
                                           AND ss.main_competition_id = nxt.competition_id
           WHERE lv.role = ss0.position_group AND lv.minutes_role >= 900 AND ss.minutes >= 450
             AND lv.score_adj IS NOT NULL AND ss.score_adj IS NOT NULL
             AND lv.competition_id <> nxt.competition_id""").fetchall()

    windows: dict[int, dict] = {}
    for pid, season, comp, level, _mins, comp1, world1, own1, _m1 in rows:
        bucket = windows.setdefault(season, {k: [] for k in ("subiu", "desceu", "mesmo_nivel")})
        bucket[sense(prior.get(comp, 1.0), prior.get(comp1, 1.0))].append(
            (float(level) - float(world1), float(level) - float(own1) if own1 is not None else None))

    out_windows = {}
    for season, groups in sorted(windows.items()):
        summary = {}
        for name, vals in groups.items():
            if not vals:
                continue
            world = [v[0] for v in vals]
            own = [v[1] for v in vals if v[1] is not None]
            summary[name] = {
                "n": len(vals),
                "nivel_menos_mundo": round(sum(world) / len(world), 1),
                "nivel_menos_liga": round(sum(own) / len(own), 1) if own else None,
            }
        out_windows[str(season)] = summary

    latest = out_windows[max(out_windows)] if out_windows else {}
    suggestion = suggest(latest, gamma)
    info = {
        "gamma": gamma,
        "altera_gamma": False,
        "janelas": out_windows,
        "sugestao": suggestion,
        "selecao": ("Quem troca de liga é amostra selecionada: costuma sair depois de temporada acima da média. "
                    "A diferença para o score na liga nova mistura volta à média, função nova e nível da liga."),
    }
    n = sum(v.get("n", 0) for v in latest.values())
    with conn.transaction():
        conn.execute("DELETE FROM mart.predictive_check WHERE check_key = 'regua_mundo'")
        conn.execute(
            """INSERT INTO mart.predictive_check (check_key, label, n, value, baseline, baseline_label, extra)
               VALUES ('regua_mundo', 'Régua mundo: nível de quem trocou de liga × score na liga nova',
                       %s, %s, NULL, NULL, %s)""",
            (n, gamma, Jsonb(info)))
        conn.execute("""INSERT INTO etl.setting (key, value, note) VALUES ('regua_mundo', %s,
                            'diagnóstico anual da régua mundo; não altera γ')
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""", (json.dumps(info, ensure_ascii=False),))
    log.info("régua mundo: %s", suggestion)
    return info
