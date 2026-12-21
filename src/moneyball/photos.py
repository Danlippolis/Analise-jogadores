"""Fotos dos jogadores servidas pela própria página (site/ph/<id da API>.webp).

O servidor de imagens da API-Sports tem limite de acessos por IP e a própria API recomenda guardar as fotos
do nosso lado. Com dezenas de fotos por tela (ranking, parecidos), o navegador do usuário batia no limite e as
fotos sumiam. Aqui cada foto é baixada uma vez, reduzida para 96 × 96 em WebP (uns 3 KB) e guardada na pasta
da página; a pasta fica no cache do GitHub Actions entre uma carga e outra, então só fotos novas são baixadas.
Foto que não existe na API (404) vira um arquivo .none, para não tentar de novo por 30 dias.
"""
from __future__ import annotations

import io
import logging
import re
import time
from pathlib import Path
from typing import Callable

import httpx
import psycopg

log = logging.getLogger(__name__)

SIZE = 96
RETRY_MISSING_DAYS = 30
ID = re.compile(r"/players/(\d+)\.png$")


def _fetch(url: str) -> bytes | None:
    r = httpx.get(url, timeout=20, headers={"User-Agent": "moneyball-analise-jogadores"}, follow_redirects=True)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.content


def to_webp(raw: bytes) -> bytes:
    from PIL import Image
    im = Image.open(io.BytesIO(raw)).convert("RGB")
    w, h = im.size
    side = min(w, h)  # recorte quadrado do centro (as da API já são quadradas)
    im = im.crop(((w - side) // 2, (h - side) // 2, (w - side) // 2 + side, (h - side) // 2 + side))
    im = im.resize((SIZE, SIZE), Image.LANCZOS)
    out = io.BytesIO()
    im.save(out, "WEBP", quality=72, method=6)
    return out.getvalue()


def wanted(conn: psycopg.Connection) -> list[tuple[str, str]]:
    """(id da API, url) dos jogadores que entraram em campo, mais minutos primeiro."""
    rows = conn.execute("""SELECT p.photo_url, sum(st.minutes) AS mins
                           FROM core.player p JOIN core.player_season_stats st USING (player_id)
                           WHERE st.minutes > 0 AND p.photo_url IS NOT NULL
                           GROUP BY p.photo_url ORDER BY mins DESC""").fetchall()
    out = []
    for url, _ in rows:
        m = ID.search(url)
        if m:
            out.append((m.group(1), url))
    return out


def sync(conn: psycopg.Connection, folder: Path, limit: int = 3000, interval: float = 0.12,
         fetch: Callable[[str], bytes | None] = _fetch) -> dict:
    """Baixa as fotos que faltam (no máximo `limit` por vez, com pausa entre elas). Devolve contagens."""
    folder.mkdir(parents=True, exist_ok=True)
    now = time.time()
    got = missing = failed = 0
    todo = []
    for pid, url in wanted(conn):
        if (folder / f"{pid}.webp").exists():
            continue
        none = folder / f"{pid}.none"
        if none.exists() and now - none.stat().st_mtime < RETRY_MISSING_DAYS * 86400:
            continue
        todo.append((pid, url))
    for pid, url in todo[:limit]:
        try:
            raw = fetch(url)
            if raw is None:
                (folder / f"{pid}.none").touch()
                missing += 1
            else:
                (folder / f"{pid}.webp").write_bytes(to_webp(raw))
                got += 1
        except Exception as e:  # noqa: BLE001 — foto é enfeite: uma falha não derruba a carga
            failed += 1
            log.warning("foto %s: %s", pid, e)
            if failed >= 25:
                log.warning("fotos: muitas falhas nesta rodada, paro por aqui e tento na próxima carga")
                break
        time.sleep(interval)
    have = sum(1 for _ in folder.glob("*.webp"))
    res = {"baixadas": got, "sem_foto": missing, "falhas": failed, "faltam": max(0, len(todo) - limit), "na_pasta": have}
    log.info("fotos: %s", res)
    return res


def available(folder: Path | None) -> set[str] | None:
    if folder is None or not folder.exists():
        return None
    return {f.stem for f in folder.glob("*.webp")}
