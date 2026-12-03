"""Autorização por relação, no estilo Zanzibar/OpenFGA, em processo (R-16).

Tuplas `(sujeito, relação, objeto)`, ex.: ("cliente:C-100231", "dono", "cartao:crd_7Q2M9X").
As tuplas são carregadas da própria API (listar_cartoes do cliente autenticado na sessão), nunca
do que o modelo ou o cliente falam. Trocar por OpenFGA/Cedar = outra implementação de `Authorizer`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

# ação -> relação exigida sobre o recurso
ACTION_RELATION = {
    "consultar_fatura": "dono",
    "propor_bloqueio": "dono",
    "bloquear_cartao": "dono",
    "consultar_operacao": "dono",
}


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str


class Authorizer(Protocol):
    def check(self, cliente_id: str, action: str, resource: str) -> Decision: ...


class TupleAuthorizer:
    def __init__(self) -> None:
        self._tuples: set[tuple[str, str, str]] = set()

    def write(self, subject: str, relation: str, obj: str) -> None:
        self._tuples.add((subject, relation, obj))

    def check(self, cliente_id: str, action: str, resource: str) -> Decision:
        relation = ACTION_RELATION.get(action)
        if relation is None:
            return Decision(False, f"acao_sem_politica:{action}")
        if (f"cliente:{cliente_id}", relation, resource) in self._tuples:
            return Decision(True, f"cliente:{cliente_id} {relation} {resource}")
        return Decision(False, "recurso_nao_pertence_ao_cliente")
