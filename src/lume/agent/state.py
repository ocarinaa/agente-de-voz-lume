"""Estado da conversa: o que a aplicação sabe com certeza (não o que o modelo acha).

- `cards`: cartões do cliente autenticado (vêm da API).
- `pending`: intenção pendente de bloqueio, vinculada a cartão + nonce (R-17).
- `operations`: operações executadas e seu estado real (R-02, R-14, R-23).
- `ledger`: fatos que podem ser falados (valores, datas, protocolos) — base da guarda de fidelidade (R-20).
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from typing import Any, Literal

from lume.agent.authz import TupleAuthorizer
from lume.bank.seed import CLIENTES

PendingStatus = Literal[
    "aguardando_apresentacao",
    "aguardando_confirmacao",
    "confirmada",
    "cancelada",
    "invalidada",
    "expirada",
    "executada",
]
OpStatus = Literal["concluida", "em_processamento", "desconhecido", "falhou", "nao_executada"]


@dataclass
class Card:
    cartao_id: str
    produto: str
    final: str
    status: str
    dia_vencimento: int

    def label(self) -> str:
        return f"{self.produto} final {self.final}"


@dataclass
class PendingAction:
    action: Literal["bloquear_cartao"]
    cartao_id: str
    final: str
    motivo: str
    nonce: str
    idempotency_key: str
    proposed_turn: int
    status: PendingStatus = "aguardando_apresentacao"
    presented_turn: int | None = None
    confirmed_turn: int | None = None

    def public(self) -> dict:
        return {
            "acao": self.action,
            "final": self.final,
            "motivo": self.motivo,
            "status": self.status,
            "nonce": self.nonce,
        }


@dataclass
class Operation:
    idempotency_key: str
    cartao_id: str
    final: str
    status: OpStatus
    operacao_id: str | None = None
    protocolo: str | None = None
    detalhe: str | None = None
    concluida_em: dict | None = None  # {"data": ISO, "hora": "HH:MM"} no horário de Brasília


@dataclass
class Ledger:
    """Fatos verificados vindos de ferramentas e da base nesta sessão."""

    money: set[str] = field(default_factory=set)  # valores normalizados "2347.85"
    dates: set[str] = field(default_factory=set)  # ISO "2026-12-10"
    protocols: set[str] = field(default_factory=set)
    kb_text: list[str] = field(default_factory=list)  # trechos da base usados (para números de regra)


# Nomes da identidade simulada, lidos do seed do banco (fonte única: "dados poderão variar" na sessão ao vivo).
# A sessão usa o do titular; a guarda de saída usa os outros para nunca falar o nome de outro cliente (R-16, R-21).
CLIENT_NAMES = {c["id"]: c["nome"] for c in CLIENTES}


@dataclass
class SessionState:
    session_id: str
    cliente_id: str
    cliente_nome: str
    origin: str
    cards: list[Card] = field(default_factory=list)
    authz: TupleAuthorizer = field(default_factory=TupleAuthorizer)
    history: list[dict[str, Any]] = field(default_factory=list)  # mensagens em blocos (sem thinking entre turnos)
    turn_index: int = 0
    active_specialist: str | None = None
    focus_final: str | None = None  # cartão em foco no contexto
    pending: PendingAction | None = None
    operations: list[Operation] = field(default_factory=list)
    ledger: Ledger = field(default_factory=Ledger)
    clarifications_in_row: int = 0
    journeys: set[str] = field(default_factory=set)  # jornadas iniciadas: A, B, C, encaminhamento
    journeys_resolved: set[str] = field(default_factory=set)  # jornadas com evidência de conclusão
    # jornadas encerradas sem execução, com motivo observável (cliente desistiu, política negou): não contam como
    # "não resolvido" (rodada 4, M1)
    journeys_closed: dict[str, str] = field(default_factory=dict)
    voz_lenta: bool = False  # o cliente pediu "mais devagar": a voz fica mais lenta até o fim do atendimento
    current_intent: str | None = None  # intenção do turno (depois das correções de rota)
    sources: list[str] = field(default_factory=list)
    escalated_protocol: str | None = None
    escalations: dict[str, str] = field(default_factory=dict)  # motivo -> protocolo (um chamado por motivo)
    # motivos de encaminhamento com evidência NESTE turno (a aplicação decide, não o modelo; R-08, R-18)
    escalation_motives: set[str] = field(default_factory=set)
    escalation_requested: set[str] = field(default_factory=set)  # pedidos explícitos ainda não atendidos
    tool_failures: int = 0  # falhas conhecidas de sistema (indisponível, timeout, resultado desconhecido)
    faturas_consultadas: set[str] = field(default_factory=set)  # finais com fatura já consultada na sessão
    # rodada 4 (04/12): último pedido de dado/ação e última falha de ferramenta (turno, intenção, especialista),
    # para "tá, e o Essencial?" e "tenta de novo" não perderem o assunto
    last_data_route: tuple[str, str] | None = None
    last_failure: tuple[int, str, str] | None = None
    ended: bool = False

    # ---------- cartões ----------
    def set_cards(self, cards: list[Card]) -> None:
        self.cards = cards
        for c in cards:
            self.authz.write(f"cliente:{self.cliente_id}", "dono", f"cartao:{c.cartao_id}")

    def card_by_final(self, final: str | None) -> Card | None:
        return next((c for c in self.cards if c.final == final), None)

    def card_by_id(self, cartao_id: str) -> Card | None:
        return next((c for c in self.cards if c.cartao_id == cartao_id), None)

    # ---------- intenção pendente ----------
    def new_pending(self, card: Card, motivo: str) -> PendingAction:
        self.pending = PendingAction(
            action="bloquear_cartao",
            cartao_id=card.cartao_id,
            final=card.final,
            motivo=motivo,
            nonce=secrets.token_hex(4),
            idempotency_key=f"blq-{self.session_id[:8]}-{secrets.token_hex(6)}",
            proposed_turn=self.turn_index,
        )
        return self.pending

    def last_operation(self, final: str) -> Operation | None:
        ops = [o for o in self.operations if o.final == final]
        return ops[-1] if ops else None

    # ---------- resumo injetado no turno (fatos da aplicação, não instruções) ----------
    def snapshot(self) -> dict:
        from lume.config import get_settings

        return {
            "cliente": self.cliente_nome.split()[0],
            # data de hoje no ambiente simulado: resolve "mês que vem" / "mês passado" (conversa 1 de 04/12)
            "data_de_hoje": get_settings().reference_date.isoformat(),
            "cartoes": [
                {"produto": c.produto, "final": c.final, "status": c.status, "dia_vencimento": c.dia_vencimento}
                for c in self.cards
            ],
            "cartao_em_foco": self.focus_final,
            "bloqueio_pendente": self.pending.public()
            if self.pending
            and self.pending.status in ("aguardando_apresentacao", "aguardando_confirmacao", "confirmada")
            else None,
            "operacoes": [{"final": o.final, "status": o.status, "protocolo": o.protocolo} for o in self.operations],
            "protocolo_encaminhamento": self.escalated_protocol,
        }
