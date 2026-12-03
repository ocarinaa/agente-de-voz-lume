"""Injeção de falhas da API simulada (R-13, R-22, R-23, R-46).

Cada regra afeta um endpoint lógico (nome da ferramenta) e pode valer para N chamadas.
Modos:
- slow:           responde normalmente após `delay_ms`.
- timeout:        espera `delay_ms` (maior que o timeout do cliente) SEM executar e responde 504.
- error_503:      indisponibilidade conhecida: responde 503 sem executar.
- lost_response:  EXECUTA a operação, grava o resultado e só então "perde" a resposta
                  (espera `delay_ms` e devolve 504). O efeito existe, o cliente não sabe.
- pending:        (bloqueio) a operação fica `em_processamento` e conclui após `delay_ms`.
"""

from __future__ import annotations

import threading
from typing import Literal

from pydantic import BaseModel, Field

FaultMode = Literal["slow", "timeout", "error_503", "lost_response", "pending"]
Endpoint = Literal[
    "listar_cartoes", "consultar_fatura", "bloquear_cartao", "consultar_operacao", "registrar_encaminhamento"
]


class FaultRule(BaseModel):
    endpoint: Endpoint
    mode: FaultMode
    delay_ms: int = Field(default=6000, ge=0, le=60_000)
    times: int = Field(default=1, ge=1, description="quantas chamadas a regra afeta")


class FaultRegistry:
    def __init__(self) -> None:
        self._rules: list[FaultRule] = []
        self._lock = threading.Lock()

    def set(self, rules: list[FaultRule]) -> None:
        with self._lock:
            self._rules = [r.model_copy() for r in rules]

    def clear(self) -> None:
        self.set([])

    def list(self) -> list[FaultRule]:
        with self._lock:
            return [r.model_copy() for r in self._rules]

    def take(self, endpoint: str) -> FaultRule | None:
        """Consome uma ocorrência da primeira regra que casa com o endpoint."""
        with self._lock:
            for r in self._rules:
                if r.endpoint == endpoint and r.times > 0:
                    r.times -= 1
                    hit = r.model_copy()
                    self._rules = [x for x in self._rules if x.times > 0]
                    return hit
        return None
