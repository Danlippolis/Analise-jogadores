"""Valor de mercado da Transfermarkt (base aberta CC0, github.com/dcaribou/transfermarkt-datasets) e câmbio.

A base publica CSVs (players.csv.gz, player_valuations.csv.gz) atualizados pelo projeto dela. Aqui:

1. Confere a versão dos arquivos (ETag); se não mudou desde a última carga, não baixa de novo.
2. Casa cada jogador nosso com um da Transfermarkt: mesma data de nascimento e pelo menos metade das
   palavras do nome em comum (sem acento, ignorando letras soltas). Empate entre dois candidatos, ou um
   jogador da Transfermarkt disputado por dois nossos, fica sem vínculo: melhor sem valor que valor errado.
   O vínculo vai para core.external_id (source 'transfermarkt').
3. Guarda o histórico de valores dos jogadores casados em core.market_value.

Câmbio: PTAX de venda do euro no fechamento, da API de dados abertos do Banco Central (olinda.bcb.gov.br),
para mostrar os valores em reais. Se o Banco Central não responder, fica o último câmbio guardado.
"""
from __future__ import annotations

import csv
import gzip
import io
import logging
import re
import unicodedata
from collections import defaultdict
from datetime import date, timedelta

import httpx
import psycopg

log = logging.getLogger(__name__)

MATCH_MIN = 0.5
SINCE = "2019-01-01"     # valores mais antigos não entram em nenhuma temporada carregada
BCB = ("https://olinda.bcb.gov.br/olinda/servico/PTAX/versao/v1/odata/CotacaoMoedaPeriodo("
       "moeda=@moeda,dataInicial=@dataInicial,dataFinalCotacao=@dataFinalCotacao)")


def words(text: str | None) -> set[str]:
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return {w for w in re.sub(r"[^a-z ]", " ", t).split() if len(w) > 1}


def name_score(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def match(ours: list[tuple], theirs: list[dict]) -> dict[int, tuple[int, float]]:
    """ours: [(player_id, name, first_name, last_name, birth_date 'AAAA-MM-DD')];
    theirs: linhas do players.csv. Devolve {player_id: (tm_player_id, nota)}."""
    by_date = defaultdict(list)
    for t in theirs:
        d = (t.get("date_of_birth") or "")[:10]
        if d:
            by_date[d].append((int(t["player_id"]), words(t.get("name")) | words(t.get("first_name")) | words(t.get("last_name"))))
    found: dict[int, tuple[int, float]] = {}
    for pid, name, first, last, born in ours:
        cands = by_date.get(str(born or "")[:10], [])
        if not cands:
            continue
        mine = words(name) | words(first) | words(last)
        scored = sorted(((name_score(mine, w), tid) for tid, w in cands), reverse=True)
        best, tid = scored[0]
        if best < MATCH_MIN or (len(scored) > 1 and scored[1][0] == best):
            continue
        found[pid] = (tid, round(best, 2))
    claims = defaultdict(list)
    for pid, (tid, _) in found.items():
        claims[tid].append(pid)
    return {pid: v for pid, v in found.items() if len(claims[v[0]]) == 1}


def _csv(client: httpx.Client, url: str):
    r = client.get(url)
    r.raise_for_status()
    return csv.DictReader(io.TextIOWrapper(gzip.GzipFile(fileobj=io.BytesIO(r.content)), encoding="utf-8"))


def _setting(conn, key: str) -> str | None:
    row = conn.execute("SELECT value FROM etl.setting WHERE key = %s", (key,)).fetchone()
    return row[0] if row else None


def sync_market(conn: psycopg.Connection, client: httpx.Client | None = None, force: bool = False) -> dict:
    base = _setting(conn, "tm_base_url") or ""
    own = client is None
    client = client or httpx.Client(timeout=180, follow_redirects=True)
    try:
        tags = []
        for f in ("players.csv.gz", "player_valuations.csv.gz", "transfers.csv.gz"):
            h = client.head(base + f)
            if f == "transfers.csv.gz" and h.status_code == 404:
                continue
            h.raise_for_status()
            tags.append(h.headers.get("etag") or h.headers.get("last-modified") or "")
        tag = "|".join(tags)
        if not force and tag and tag == (_setting(conn, "tm_etag") or ""):
            log.info("valor de mercado: base sem mudança desde a última carga")
            linked = conn.execute("SELECT count(*) FROM core.external_id WHERE source = 'transfermarkt' AND entity = 'player'").fetchone()[0]
            return {"skipped": True, "linked": linked}
        theirs = list(_csv(client, base + "players.csv.gz"))
        ours = conn.execute("""SELECT player_id, name, first_name, last_name, birth_date FROM core.player
                               WHERE birth_date IS NOT NULL""").fetchall()
        links = match(ours, theirs)
        wanted = {tid for tid, _ in links.values()}
        values = []
        for v in _csv(client, base + "player_valuations.csv.gz"):
            tid = int(v["player_id"])
            if tid in wanted and v["date"] >= SINCE and v.get("market_value_in_eur"):
                values.append((tid, v["date"][:10], int(float(v["market_value_in_eur"])),
                               v.get("current_club_name") or None, v.get("player_club_domestic_competition_id") or None))
        by_tid = {tid: pid for pid, (tid, _) in links.items()}
        transfers = []
        try:
            for t in _csv(client, base + "transfers.csv.gz"):
                pid = by_tid.get(int(t["player_id"]))
                if pid is None or not t.get("transfer_date") or t["transfer_date"] < "2010-01-01" or not t.get("to_club_name"):
                    continue
                fee = t.get("transfer_fee")
                fee = None if fee in (None, "") else int(float(fee))
                transfers.append((pid, t["transfer_date"][:10], t.get("from_club_name") or None, t["to_club_name"],
                                  fee if fee else None, "compra" if fee else ("sem custo" if fee == 0 else "nao divulgado")))
        except httpx.HTTPError as e:      # arquivo opcional: sem ele, fica só sem o custo da contratação
            log.warning("transferências da base aberta: não baixou (%s)", e)
        with conn.transaction():
            conn.execute("DELETE FROM core.transfer WHERE source = 'transfermarkt'")
            with conn.cursor() as cur:
                cur.executemany("""INSERT INTO core.transfer (source, player_id, transfer_date, from_club, to_club, fee_eur, kind)
                                   VALUES ('transfermarkt', %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""", transfers)
            conn.execute("DELETE FROM core.external_id WHERE source = 'transfermarkt' AND entity = 'player'")
            with conn.cursor() as cur:
                cur.executemany("""INSERT INTO core.external_id (source, entity, external_id, internal_id)
                                   VALUES ('transfermarkt', 'player', %s, %s)""",
                                [(str(tid), pid) for pid, (tid, _) in links.items()])
            conn.execute("DELETE FROM core.market_value")
            with conn.cursor() as cur, cur.copy("""COPY core.market_value (tm_player_id, value_date, value_eur, club_name, comp_code)
                                                  FROM STDIN""") as cp:
                seen = set()
                for row in values:
                    if (row[0], row[1]) not in seen:
                        seen.add((row[0], row[1]))
                        cp.write_row(row)
            conn.execute("UPDATE etl.setting SET value = %s WHERE key = 'tm_etag'", (tag,))
        last = max((v[1] for v in values), default=None)
        log.info("valor de mercado: %s de %s jogadores casados, %s valores (último em %s), %s transferências",
                 len(links), len(ours), len(values), last, len(transfers))
        return {"skipped": False, "linked": len(links), "players": len(ours), "values": len(values), "last": last,
                "transfers": len(transfers)}
    finally:
        if own:
            client.close()


def sync_fx(conn: psycopg.Connection, client: httpx.Client | None = None, today: date | None = None) -> dict:
    today = today or date.today()
    start = today - timedelta(days=15)
    own = client is None
    client = client or httpx.Client(timeout=30, follow_redirects=True)
    try:
        r = client.get(BCB, params={"@moeda": "'EUR'", "@dataInicial": start.strftime("'%m-%d-%Y'"),
                                    "@dataFinalCotacao": today.strftime("'%m-%d-%Y'"), "$format": "json",
                                    "$select": "cotacaoVenda,dataHoraCotacao,tipoBoletim"})
        r.raise_for_status()
        rows = [(x["dataHoraCotacao"][:10], x["cotacaoVenda"]) for x in r.json().get("value", [])
                if x.get("tipoBoletim") == "Fechamento"]
    except (httpx.HTTPError, ValueError, KeyError) as e:
        log.warning("câmbio: Banco Central não respondeu (%s); fica o último guardado", e)
        rows = []
    finally:
        if own:
            client.close()
    with conn.transaction():
        for d, brl in rows:
            conn.execute("""INSERT INTO core.fx_rate (currency, rate_date, brl) VALUES ('EUR', %s, %s)
                            ON CONFLICT (currency, rate_date) DO UPDATE SET brl = EXCLUDED.brl""", (d, brl))
    last = conn.execute("SELECT rate_date, brl FROM core.fx_rate WHERE currency = 'EUR' ORDER BY rate_date DESC LIMIT 1").fetchone()
    return {"new": len(rows), "last": last}


FEE = re.compile(r"(€|&euro;|eur)?\s*([\d]+(?:[.,]\d+)?)\s*([MK])\b\s*(€)?", re.I)


def parse_api_fee(text: str | None) -> tuple[str, int | None]:
    """'€ 1.1M' / '7.6M €' / '95K' / 'Free' / 'Loan' / 'N/A' / 'Transfer' -> (kind, valor em euro).
    Libra e dólar ficam como não divulgado (sem câmbio confiável na data)."""
    t = (text or "").strip()
    low = t.lower()
    if not t or low in ("n/a", "-", "transfer", "€ n/a", "swap", "player swap", "raise"):
        return "nao divulgado", None
    if "loan" in low or "empr" in low:
        return "emprestimo", None
    if "free" in low or "livre" in low:
        return "sem custo", None
    if "£" in t or "&pound;" in low or "$" in t:
        return "nao divulgado", None
    m = FEE.search(t)
    if not m:
        return "nao divulgado", None
    value = float(m.group(2).replace(",", "."))
    value *= 1_000_000 if m.group(3).upper() == "M" else 1_000
    return ("compra", int(value)) if value > 0 else ("sem custo", None)
