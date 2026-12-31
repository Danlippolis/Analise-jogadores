"""Score pela função de cada jogo (ver db/migrations/026_role_blend.sql).

Para cada jogador × competição × temporada que jogou pelo menos role_split_min_other minutos fora da função
principal, a produção jogo a jogo (core.player_match_stats) é separada pela casa de cada partida na escalação
(core.fixture_lineup.slot_role). Quem entrou do banco conta na função principal da temporada, e uma função com
menos de role_chunk_min_minutes minutos volta para a principal.

Cada bloco passa pelo mesmo tratamento da temporada:

- reconciliação: o jogo a jogo da API não soma exatamente o total da temporada, então cada métrica do bloco é
  multiplicada por (valor da temporada ÷ valor do jogo a jogo inteiro), entre 0,5 e 2;
- posse de bola e minutos saindo do banco: o mesmo fator da temporada (value_padj ÷ value);
- puxada para a média da função do bloco, com o K dela (mart.player_metric.k), pelos minutos (ou tentativas) do
  bloco;
- percentil contra os jogadores daquela função (régua = elegíveis, sem o próprio jogador): na liga, no país e no
  mundo, com o nível da liga igual ao da temporada;
- score do bloco com os pesos da função (cobertura mínima de 50% dos pesos, como na temporada).

Métricas sem jogo a jogo (ex.: vezes driblado) entram no bloco com o valor tratado da temporada; as da PitchAPI vão
por bloco, por 90 dos minutos dos jogos com análise. O score
combinado é a média dos blocos pesada pelos minutos; só é gravado para quem ficou com dois blocos ou mais.
"""
from __future__ import annotations

import bisect
import logging
import math
from collections import defaultdict

import psycopg

from .metrics import apply_strength, league_strength

log = logging.getLogger(__name__)

FIELD_ROLES = ("cb", "fb", "dm", "b2b", "am", "w", "st")
GK_ONLY = ("saves90", "conceded90", "save_pct", "gk_prevented90", "gk_sweeper90", "gk_claim_pct")

# métrica → (sucessos, tentativas) a partir das somas do bloco; tentativas None = por 90 minutos
def _match_metrics(t: dict) -> dict[str, tuple[float, float | None]]:
    n90 = t["minutes"] / 90.0
    if n90 <= 0:
        return {}
    per = lambda x: (x / n90, None)
    out = {
        "goals90": per(t["goals"]), "np_goals90": per(t["goals"] - t["pen_scored"]),
        "assists90": per(t["assists"]), "ga90": per(t["goals"] + t["assists"]),
        "shots90": per(t["shots"]), "shots_on90": per(t["shots_on"]),
        "key_passes90": per(t["key_passes"]), "passes90": per(t["passes"]),
        "tackles90": per(t["tackles"]), "interceptions90": per(t["interceptions"]),
        "blocks90": per(t["blocks"]), "recoveries90": per(t["tackles"] + t["interceptions"]),
        "duels_won90": per(t["duels_won"]), "dribbles90": per(t["dribbles_won"]),
        "fouls_drawn90": per(t["fouls_drawn"]), "fouls_committed90": per(t["fouls_committed"]),
        "cards90": per(t["yellow"] + 2 * t["red"]),
    }
    for key, s, a in (("duel_pct", "duels_won", "duels"), ("dribble_pct", "dribbles_won", "dribbles"),
                      ("shot_on_pct", "shots_on", "shots"), ("conversion", "goals", "shots")):
        if t[a] > 0 and t[s] <= t[a]:
            out[key] = (t[s] / t[a], float(t[a]))
    if t["rating_min"] > 0:
        out["rating"] = (t["rating_sum"] / t["rating_min"], None)
    # PitchAPI: por 90 só dos minutos dos jogos com análise
    a90 = t["adv_minutes"] / 90.0
    if a90 > 0:
        for key, col in ADV_PER90.items():
            out[key] = (t[col] / a90, None)
        if t["a_aerials"] > 0 and t["a_aerials_won"] <= t["a_aerials"]:
            out["aerial_pct"] = (t["a_aerials_won"] / t["a_aerials"], float(t["a_aerials"]))
    b90 = t["adv2_minutes"] / 90.0      # segunda leva: só os jogos baixados de novo
    if b90 > 0:
        for key, col in ADV2_PER90.items():
            out[key] = (t[col] / b90, None)
    return out


ADV_PER90 = {"prog_passes90": "a_prog_passes", "passes_box90": "a_passes_box", "prog_carries90": "a_prog_carries",
             "carries_final3_90": "a_carries_final3", "sca90": "a_sca", "xag90": "a_xag", "xg_buildup90": "a_xg_buildup",
             "xt90": "a_xt", "clearances90": "a_clearances", "aerials_won90": "a_aerials_won"}
ADV_SRC = ("prog_passes", "passes_box", "prog_carries", "carries_final3", "sca", "xag", "xg_buildup", "xt",
           "clearances", "aerials", "aerials_won")
ADV2_PER90 = {"sca_open90": "a_sca_open", "losses90": "a_losses", "vaep_off90": "a_vaep_off", "vaep_def90": "a_vaep_def"}
ADV2_SRC = ("sca_open", "losses", "vaep_off", "vaep_def")
ADV_STAT = tuple("a_" + c for c in ADV_SRC) + ("adv_minutes",) + tuple("a_" + c for c in ADV2_SRC) + ("adv2_minutes",)
ADV_KEYS = set(ADV_PER90) | {"aerial_pct"}


STAT_COLS = ("goals", "pen_scored", "assists", "shots", "shots_on", "key_passes", "passes", "tackles",
             "interceptions", "blocks", "duels", "duels_won", "dribbles", "dribbles_won", "fouls_drawn",
             "fouls_committed", "yellow", "red")


def _empty() -> dict:
    return {**{c: 0 for c in STAT_COLS}, **{c: 0 for c in ADV_STAT}, "minutes": 0, "matches": 0, "rating_sum": 0.0,
            "rating_min": 0}


def _add(t: dict, row: dict) -> None:
    m = row["minutes"] or 0
    t["minutes"] += m
    t["matches"] += 1
    for c in STAT_COLS:
        t[c] += row[c] or 0
    if row.get("adv_minutes"):
        for c in ADV_STAT:
            t[c] += float(row[c] or 0)
    if row["rating"] is not None and m > 0:
        t["rating_sum"] += float(row["rating"]) * m
        t["rating_min"] += m


def _settings(conn) -> dict:
    s = dict(conn.execute("SELECT key, value FROM etl.setting").fetchall())
    return {"chunk_min": float(s.get("role_chunk_min_minutes", 90)), "min_other": float(s.get("role_split_min_other", 180)),
            "k_min": float(s.get("shrink_minutes", 600)), "k_att": float(s.get("shrink_attempts", 50)),
            "scale_defensive": s.get("league_scale_defensive", "0") == "1"}


class Ref:
    """Régua de uma função × métrica: valores ordenados, com o do próprio jogador tirado na hora da conta."""
    __slots__ = ("vals", "own", "mu", "sd")

    def __init__(self, pairs: list[tuple[float, int]]):
        self.vals = sorted(o for o, _ in pairs)
        self.own = {p: o for o, p in pairs}
        n = len(self.vals)
        self.mu = sum(self.vals) / n if n else 0.0
        self.sd = math.sqrt(sum((v - self.mu) ** 2 for v in self.vals) / n) if n else 0.0

    def zp(self, x: float) -> float | None:
        """Pontos como em mart.player_metric.zp: 50 + 50/3 × desvios-padrão (limite ±3)."""
        if not self.vals:
            return None
        z = (x - self.mu) / self.sd if self.sd > 1e-9 * (abs(self.mu) + 1) else 0.0
        return round(50 + 50 / 3 * max(-3.0, min(3.0, z)), 1)

    def pct(self, x: float, pid: int) -> float | None:
        """Percentil como em mart.player_metric: parte dos outros jogadores que ficou abaixo."""
        below = bisect.bisect_left(self.vals, x)
        n = len(self.vals)
        o = self.own.get(pid)
        if o is not None:
            n -= 1
            if o < x:
                below -= 1
        if n <= 0:
            return None
        return round(100 * min(1.0, max(0, below) / n), 1)


def _score(pcts: dict[str, float], weights: dict[str, float], curve: tuple | None = None) -> tuple[float | None, float]:
    """Média pesada (percentis ou pontos). curve = (média, desvio) da régua: leva a média de pontos à escala 0-100
    como em mart.player_score (1/(1+e^(-1,7017x)) ≈ Φ(x)); None = método antigo, a média já é o score."""
    weights = {m: w for m, w in weights.items() if w > 0}
    tot = sum(weights.values())
    avail = {m: w for m, w in weights.items() if pcts.get(m) is not None}
    cov = sum(avail.values()) / tot if tot else 0
    if cov < 0.5:
        return None, cov
    raw = sum(w * pcts[m] for m, w in avail.items()) / sum(avail.values())
    if curve is None:
        return round(raw, 1), cov
    mu, sd = curve
    if mu is None or not sd:
        return None, cov
    return round(100 / (1 + math.exp(-1.7017 * (raw - mu) / sd)), 1), cov


def compute(conn: psycopg.Connection) -> dict:
    cfg = _settings(conn)
    kind = {m: (d, k) for m, d, k in conn.execute("SELECT metric, direction, kind FROM mart.metric_def")}
    weights: dict[str, dict[str, float]] = defaultdict(dict)
    for prof, metric, w in conn.execute("SELECT profile, metric, weight::float FROM mart.profile_weight"):
        weights[prof][metric] = w
    strength = {cid: (float(a), float(o)) for cid, a, o in conn.execute(
        "SELECT competition_id, coalesce(strength_attack, strength)::float, coalesce(strength_other, strength)::float FROM mart.competition_level")}
    country = dict(conn.execute("SELECT competition_id, country FROM core.competition"))
    skill_w: dict[str, dict[str, float]] = defaultdict(dict)
    for sk, metric, w in conn.execute(
            """SELECT m.skill, m.metric, m.weight::float FROM mart.skill_metric m JOIN mart.skill_def d USING (skill)
               WHERE d.applies <> 'gk'"""):
        skill_w[sk][metric] = w
    # temporadas com score de jogadores de campo e função conhecida
    z = conn.execute("SELECT value FROM etl.setting WHERE key = 'score_method'").fetchone()
    use_z = not (z and z[0] == "pct")
    # régua do score (média e desvio da média de pontos de quem tem o mínimo de minutos), por liga, mundo e país
    curves = {"l": {}, "w": {}, "c": {}}
    if use_z:
        for c, s_, g, mu, sd in conn.execute(
                "SELECT DISTINCT competition_id, season, position_group, raw_mu::float, raw_sd::float FROM mart.player_score"):
            curves["l"][(c, s_, g)] = (mu, sd)
        for s_, g, mu, sd in conn.execute(
                "SELECT DISTINCT season, position_group, raw_mu::float, raw_sd::float FROM mart.player_score_adj"):
            curves["w"][(s_, g)] = (mu, sd)
        for c, s_, g, mu, sd in conn.execute(
                """SELECT DISTINCT cm.country, sc.season, sc.position_group, sc.raw_mu::float, sc.raw_sd::float
                   FROM mart.player_score_country sc JOIN core.competition cm USING (competition_id)"""):
            curves["c"][(c, s_, g)] = (mu, sd)
    cfg["curves"] = curves if use_z else None
    groups = {(p, c, s): g for p, c, s, g in conn.execute(
        """SELECT g.player_id, g.competition_id, g.season, g.position_group FROM mart.player_group g
           JOIN mart.player_score sc USING (player_id, competition_id, season)
           WHERE sc.score IS NOT NULL AND g.position_group = ANY(%s)""", (list(FIELD_ROLES),))}
    seasons = sorted({s for _, _, s in groups})
    chunks_out, blend_out, metrics_out, skills_out = [], [], [], []
    for season in seasons:
        _season(conn, season, cfg, kind, weights, skill_w, strength, country, groups, chunks_out, blend_out,
                metrics_out, skills_out)
    with conn.transaction():
        conn.execute("DELETE FROM mart.player_role_score")
        conn.execute("DELETE FROM mart.player_role_blend")
        conn.execute("DELETE FROM mart.player_role_metric")
        conn.execute("DELETE FROM mart.player_role_skill")
        with conn.cursor() as cur:
            cur.executemany("""INSERT INTO mart.player_role_score (player_id, competition_id, season, role, minutes, matches,
                                                                   score, score_adj, score_country, coverage)
                               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""", chunks_out)
            cur.executemany("""INSERT INTO mart.player_role_blend (player_id, competition_id, season, score, score_adj,
                                                                   score_country, minutes, roles)
                               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""", blend_out)
            cur.executemany("""INSERT INTO mart.player_role_metric (player_id, competition_id, season, role, metric, value,
                                                                    percentile, percentile_adj, percentile_country)
                               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""", metrics_out)
            cur.executemany("""INSERT INTO mart.player_role_skill (player_id, competition_id, season, role, skill,
                                                                   own_level, adj_level, country_level)
                               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""", skills_out)
    res = {"blended": len(blend_out), "chunks": len(chunks_out)}
    log.info("score por função de cada jogo: %s temporadas separadas em %s blocos", res["blended"], res["chunks"])
    return res


def _level(pcts: dict[str, float], ws: dict[str, float]) -> float | None:
    avail = {m: w for m, w in ws.items() if pcts.get(m) is not None}
    return round(sum(w * pcts[m] for m, w in avail.items()) / sum(avail.values()), 1) if avail else None


def _season(conn, season, cfg, kind, weights, skill_w, strength, country, groups, chunks_out, blend_out,
            metrics_out, skills_out):
    # jogo a jogo da temporada, com a casa na escalação (só titulares têm casa)
    rows = conn.execute(
        f"""SELECT ms.player_id, f.competition_id, ms.minutes, ms.rating, {', '.join('ms.' + c for c in STAT_COLS)},
                   CASE WHEN fl.starter THEN fl.slot_role END AS role,
                   {', '.join('a.' + c for c in ADV_SRC)}, CASE WHEN a.minutes > 0 THEN a.minutes END,
                   a.sca - a.sca_dead, coalesce(a.miscontrols, 0) + coalesce(a.dispossessed, 0), a.vaep_off, a.vaep_def,
                   CASE WHEN a.minutes > 0 AND a.sca_dead IS NOT NULL THEN a.minutes END
            FROM core.player_match_stats ms
            JOIN core.fixture f USING (fixture_id)
            LEFT JOIN core.fixture_lineup fl USING (fixture_id, player_id)
            LEFT JOIN core.player_match_advanced a USING (fixture_id, player_id)
            WHERE f.season = %s AND ms.minutes > 0""", (season,))
    cols = ["player_id", "competition_id", "minutes", "rating", *STAT_COLS, "role", *ADV_STAT]
    by_player: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        r = dict(zip(cols, r))
        key = (r["player_id"], r["competition_id"], season)
        if key in groups:
            by_player[key].append(r)
    # quem tem minutos suficientes fora da função principal
    cand = {}
    for key, ms in by_player.items():
        main = groups[key]
        other = sum(r["minutes"] for r in ms if r["role"] and r["role"] != main and r["role"] in FIELD_ROLES)
        if other >= cfg["min_other"]:
            cand[key] = ms
    if not cand:
        return
    # números tratados da temporada (liga) e no nível do mundo, para régua, média da função, K e fatores
    pm = conn.execute(
        """SELECT player_id, competition_id, position_group, metric, minutes, eligible, value, value_padj, value_model,
                  succ, att, k
           FROM mart.player_metric WHERE season = %s AND position_group = ANY(%s)""", (season, list(FIELD_ROLES))).fetchall()
    ref_league = defaultdict(list)       # (comp, role, metric) → [(ord, player_id)]
    mean_acc = defaultdict(lambda: [0.0, 0.0])
    k_of = {}
    own = {}                             # (player, comp, metric) → (value, value_padj, value_model)
    for pid, comp, role, metric, mins, elig, v, vp, vm, succ, att, k in pm:
        d = kind[metric][0]
        if elig and vm is not None:
            ref_league[(comp, role, metric)].append((vm * d, pid))
        acc = mean_acc[(comp, role, metric)]
        if att is not None:
            acc[0] += succ or 0
            acc[1] += att or 0
        elif vp is not None and mins:
            acc[0] += vp * mins
            acc[1] += mins
        k_of[(comp, role, metric)] = k
        own[(pid, comp, metric)] = (v, vp, vm, att)
    mean = {key: (a[0] / a[1] if a[1] else None) for key, a in mean_acc.items()}
    adj = conn.execute(
        """SELECT player_id, competition_id, position_group, metric, country, value_adj FROM mart.player_metric_adj
           WHERE season = %s AND eligible AND position_group = ANY(%s)""", (season, list(FIELD_ROLES))).fetchall()
    ref_world, ref_country = defaultdict(list), defaultdict(list)
    for pid, comp, role, metric, ctry, va in adj:
        if va is None:
            continue
        o = va * kind[metric][0]
        ref_world[(role, metric)].append((o, pid))
        ref_country[(ctry, role, metric)].append((o, pid))
    ref_league = {k: Ref(v) for k, v in ref_league.items()}
    ref_world = {k: Ref(v) for k, v in ref_world.items()}
    ref_country = {k: Ref(v) for k, v in ref_country.items()}
    pct = lambda refs, key, x, pid: refs[key].pct(x, pid) if key in refs else None

    for (pid, comp, _), ms in cand.items():
        main = groups[(pid, comp, season)]
        parts: dict[str, dict] = defaultdict(_empty)
        for r in ms:
            role = r["role"] if r["role"] in FIELD_ROLES else main
            _add(parts[role], r)
        for role in [r for r in parts if r != main and parts[r]["minutes"] < cfg["chunk_min"]]:
            small = parts.pop(role)
            t = parts[main]
            for c in [*STAT_COLS, *ADV_STAT, "minutes", "matches", "rating_sum", "rating_min"]:
                t[c] += small[c]
        if len(parts) < 2:
            continue
        total = _empty()
        for t in parts.values():
            for c in [*STAT_COLS, *ADV_STAT, "minutes", "matches", "rating_sum", "rating_min"]:
                total[c] += t[c]
        tot_vals = _match_metrics(total)
        s_att, s_oth = strength.get(comp, (1.0, 1.0))
        res, cand_chunks, cand_metrics, cand_skills = {}, [], [], []
        for role, t in parts.items():
            vals = _match_metrics(t)
            pct_l, pct_w, pct_c = {}, {}, {}
            zp_l, zp_w, zp_c = {}, {}, {}
            for metric in kind:
                if metric in GK_ONLY:
                    continue
                d, kd = kind[metric]
                o = own.get((pid, comp, metric))
                if o is None:
                    continue
                v_season, vp_season, vm_season, att_season = o
                key = (comp, role, metric)
                shown = vals[metric][0] if metric in vals else v_season
                if metric in vals:
                    val, att = vals[metric]
                    mt = tot_vals.get(metric, (None, None))[0]
                    f = (v_season / mt) if v_season is not None and mt else 1.0
                    f = min(2.0, max(0.5, f)) if math.isfinite(f) else 1.0
                    pad = (vp_season / v_season) if v_season and vp_season is not None else 1.0
                    val = val * f * pad
                    mu = mean.get(key)
                    k = k_of.get(key) or (cfg["k_att"] if att is not None else cfg["k_min"])
                    n = (att if att is not None else t["adv_minutes"] if metric in ADV_KEYS
                         else t["adv2_minutes"] if metric in ADV2_PER90 else t["minutes"])
                    vm = (val * n + mu * k) / (n + k) if mu is not None else val
                else:
                    vm = vm_season          # sem jogo a jogo: valor tratado da temporada
                if vm is None:
                    continue
                pct_l[metric] = pct(ref_league, key, vm * d, pid)
                zp_l[metric] = ref_league[key].zp(vm * d) if key in ref_league else None
                s = league_strength(metric, s_att, s_oth, cfg.get("scale_defensive", False))
                va = apply_strength(vm, kd, d, s)
                pct_w[metric] = pct(ref_world, (role, metric), va * d, pid)
                pct_c[metric] = pct(ref_country, (country.get(comp), role, metric), va * d, pid)
                zp_w[metric] = ref_world[(role, metric)].zp(va * d) if (role, metric) in ref_world else None
                ck = (country.get(comp), role, metric)
                zp_c[metric] = ref_country[ck].zp(va * d) if ck in ref_country else None
                cand_metrics.append((pid, comp, season, role, metric, shown, pct_l[metric], pct_w[metric], pct_c[metric]))
            for sk, ws in skill_w.items():
                cand_skills.append((pid, comp, season, role, sk, _level(pct_l, ws), _level(pct_w, ws), _level(pct_c, ws)))
            cv = cfg["curves"]
            if cv is None:
                sc, cov = _score(pct_l, weights[role])
                sa, _ = _score(pct_w, weights[role])
                sco, _ = _score(pct_c, weights[role])
            else:   # pontos, levados à escala 0-100 pela régua da função na liga, no mundo e no país
                sc, cov = _score(zp_l, weights[role], cv["l"].get((comp, season, role), (None, None)))
                sa, _ = _score(zp_w, weights[role], cv["w"].get((season, role), (None, None)))
                sco, _ = _score(zp_c, weights[role], cv["c"].get((country.get(comp), season, role), (None, None)))
            res[role] = (t["minutes"], t["matches"], sc, sa, sco, cov)
            cand_chunks.append((pid, comp, season, role, t["minutes"], t["matches"], sc, sa, sco, round(cov, 2)))
        ok = {r: v for r, v in res.items() if v[2] is not None and v[3] is not None and v[4] is not None}
        if len(ok) < 2:
            continue
        chunks_out.extend(cand_chunks)
        metrics_out.extend(cand_metrics)
        skills_out.extend(cand_skills)
        mins = sum(v[0] for v in ok.values())
        avg = lambda i: round(sum(v[0] * v[i] for v in ok.values()) / mins, 1)
        blend_out.append((pid, comp, season, avg(2), avg(3), avg(4), mins, len(ok)))
