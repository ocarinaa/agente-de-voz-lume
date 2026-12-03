"""Cliente da API bancária com timeout, tentativas limitadas e classificação de resultado (R-22).

Classificação (separa falha conhecida de resultado desconhecido):
- ok            2xx
- erro          4xx: falha conhecida de negócio (ex.: cartao_ja_bloqueado), nada foi feito
- indisponivel  503 / conexão recusada: falha conhecida, nada foi feito
- timeout       leitura sem resposta a tempo
- desconhecido  ESCRITA sem resposta (timeout/504): pode ter sido efetivada → reconciliar (R-23)
Leituras são repetidas no máximo `tool_max_retries` vezes; escritas nunca são repetidas às cegas.
"""

from __future__ import annotations

import time
from typing import Any, Literal

import httpx
from pydantic import BaseModel

from lume.config import Settings, get_settings

Outcome = Literal["ok", "erro", "indisponivel", "timeout", "desconhecido"]


class ToolOutcome(BaseModel):
    status: Outcome
    http_status: int | None = None
    data: dict[str, Any] | None = None
    error_code: str | None = None
    duration_ms: float
    attempts: int


class BankClient:
    def __init__(self, settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.s = settings or get_settings()
        self._client = httpx.AsyncClient(
            base_url=self.s.bank_api_url,
            timeout=httpx.Timeout(self.s.tool_timeout_ms / 1000),
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def request(
        self,
        method: str,
        path: str,
        *,
        cliente_id: str,
        json: dict | None = None,
        params: dict | None = None,
        write: bool = False,
    ) -> ToolOutcome:
        attempts = 0
        max_attempts = 1 if write else 1 + self.s.tool_max_retries
        t0 = time.perf_counter()
        last: ToolOutcome | None = None
        while attempts < max_attempts:
            attempts += 1
            try:
                r = await self._client.request(
                    method, path, json=json, params=params, headers={"X-Cliente-Id": cliente_id}
                )
            except httpx.TimeoutException:
                last = self._mk("desconhecido" if write else "timeout", t0, attempts)
                continue
            except httpx.TransportError:
                last = self._mk("indisponivel", t0, attempts, error_code="conexao_recusada")
                continue
            if r.is_success:
                return self._mk("ok", t0, attempts, r.status_code, data=r.json())
            detail = _detail(r)
            if r.status_code == 504:
                last = self._mk(
                    "desconhecido" if write else "timeout", t0, attempts, r.status_code, error_code="gateway_timeout"
                )
                continue
            if r.status_code == 503:
                last = self._mk("indisponivel", t0, attempts, r.status_code, error_code="servico_indisponivel")
                continue
            return self._mk(
                "erro",
                t0,
                attempts,
                r.status_code,
                data=detail,
                error_code=str(detail.get("erro", f"http_{r.status_code}")),
            )
        assert last is not None
        return last

    @staticmethod
    def _mk(
        status: Outcome,
        t0: float,
        attempts: int,
        http_status: int | None = None,
        *,
        data: dict | None = None,
        error_code: str | None = None,
    ) -> ToolOutcome:
        return ToolOutcome(
            status=status,
            http_status=http_status,
            data=data,
            error_code=error_code,
            duration_ms=round((time.perf_counter() - t0) * 1000, 1),
            attempts=attempts,
        )


def _detail(r: httpx.Response) -> dict:
    try:
        body = r.json()
    except ValueError:
        return {}
    d = body.get("detail", body) if isinstance(body, dict) else {}
    return d if isinstance(d, dict) else {"erro": str(d)}
