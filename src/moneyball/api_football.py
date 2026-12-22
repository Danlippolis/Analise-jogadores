"""Cliente da API-Football v3 com controle de ritmo e de cota."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Iterator

import httpx

log = logging.getLogger(__name__)
BASE_URL = "https://v3.football.api-sports.io"


class ApiError(RuntimeError):
    pass


class QuotaExhausted(ApiError):
    """Acabou a cota do dia (ou o teto desta execução)."""


class PlanLimit(ApiError):
    """O plano não permite o pedido (temporada fora do plano, página além do limite etc.)."""


@dataclass
class ApiFootball:
    key: str
    min_interval: float = 6.5          # o plano grátis aceita ~10 req/min
    max_requests: int = 90             # teto desta execução (o grátis tem 100/dia)
    timeout: float = 30.0
    requests_used: int = 0
    page_cap: int | None = None        # descoberto na 1ª recusa do plano; evita pedir páginas que ele não dá
    transport: httpx.BaseTransport | None = field(default=None, repr=False)  # para testes
    _last: float = field(default=0.0, repr=False)
    _client: httpx.Client | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        self._client = httpx.Client(base_url=BASE_URL, timeout=self.timeout,
                                    headers={"x-apisports-key": self.key}, transport=self.transport)

    def close(self) -> None:
        if self._client:
            self._client.close()

    def __enter__(self) -> "ApiFootball":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def get(self, endpoint: str, **params: Any) -> dict:
        """GET com espera entre chamadas e até 3 tentativas em 429/5xx e em falha de rede (tempo esgotado etc.)."""
        if self.requests_used >= self.max_requests:
            raise QuotaExhausted(f"teto de {self.max_requests} requisições desta execução atingido")
        for attempt in range(3):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            self.requests_used += 1
            try:
                r = self._client.get(f"/{endpoint}", params=params)
            except httpx.TransportError as e:   # tempo esgotado, conexão caída: tenta de novo, com espera maior
                log.warning("%s %s: %s, tentativa %s", endpoint, params, type(e).__name__, attempt + 1)
                time.sleep(max(self.min_interval, 1) * 5 * (attempt + 1))
                continue
            if r.status_code == 429 or r.status_code >= 500:
                log.warning("%s %s: HTTP %s, tentativa %s", endpoint, params, r.status_code, attempt + 1)
                time.sleep(self.min_interval * (attempt + 2))
                continue
            r.raise_for_status()
            body = r.json()
            remaining = r.headers.get("x-ratelimit-requests-remaining")
            if remaining is not None:
                log.info("%s %s · cota restante hoje: %s", endpoint, params, remaining)
            errors = body.get("errors")
            # a API responde 200 com {"errors": {...}} para chave inválida, cota esgotada etc.
            if errors:
                msg = "; ".join(f"{k}: {v}" for k, v in errors.items()) if isinstance(errors, dict) else str(errors)
                keys = set(errors) if isinstance(errors, dict) else set()
                if "plan" in keys:
                    if "season" in msg.lower():
                        msg += " | o plano grátis da API-Football só cobre temporadas passadas: rode com --season " \
                               "(ou a variável SEASON do repositório) ou assine um plano pago"
                    raise PlanLimit(msg)
                if keys & {"requests", "rateLimit"}:
                    raise QuotaExhausted(msg)
                raise ApiError(msg)
            return body
        raise ApiError(f"{endpoint} {params}: falhou depois de 3 tentativas")

    def pages(self, endpoint: str, **params: Any) -> Iterator[tuple[int, dict]]:
        """Percorre todas as páginas (o /players devolve 20 por página).

        Se o plano limitar o número de páginas (o grátis só aceita até a 3), para ali e avisa no log.
        """
        page = 1
        while True:
            try:
                body = self.get(endpoint, **params, page=page)
            except PlanLimit as e:
                if page > 1 and "page" in str(e).lower():
                    self.page_cap = page - 1
                    log.warning("%s %s: o plano só deixa ler até a página %s; o resto ficou de fora",
                                endpoint, params, self.page_cap)
                    return
                raise
            yield page, body
            total = (body.get("paging") or {}).get("total") or 1
            if page >= total:
                return
            if self.page_cap and page >= self.page_cap:
                log.warning("%s %s: %s páginas, o plano só dá %s; o resto ficou de fora",
                            endpoint, params, total, self.page_cap)
                return
            page += 1
