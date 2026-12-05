"""Guardrails ANTES das ferramentas (R-16, R-17, R-18, R-22). O modelo pede; a aplicação decide.

ToolGate.authorize, em ordem:
 1. ferramenta existe;  2. está na allowlist do especialista ativo;
 3. argumentos válidos (Pydantic, campos extras proibidos);
 4. cartão resolvido SÓ entre os cartões do cliente da sessão + checagem de posse (Authorizer);
 5. orçamento de chamadas por turno e bloqueio de chamada repetida (ciclo infinito);
 6. bloquear_cartao: exige intenção pendente CONFIRMADA neste turno, para o MESMO cartão.
 7. registrar_encaminhamento: o motivo precisa ter evidência neste turno (o cliente pediu uma pessoa, o pedido
    está fora do escopo, a Lume não entendeu três vezes, houve falha de sistema, ou o cliente aceitou a oferta).

ConfirmationGate.evaluate roda no início de cada turno do cliente, de forma determinística, e
só aceita confirmação se: a pergunta foi apresentada (entregue/ouvida) no turno anterior, a fala
é afirmativa sem negação/hesitação/pergunta, não cita outro cartão, e o roteador concorda.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from lume.agent.state import Card, SessionState
from lume.agent.tools import ALLOWLIST, TOOLS
from lume.kb.retriever import normalize

# ===================================================================== fala no ar (R-12)
# Usado no servidor de voz (espera a continuação antes de começar o turno) e no orquestrador (a marca
# fala_incompleta do roteador só vale se o texto parecer cortado: "Fatura do Platinum." não é incompleta).
_DANGLING = re.compile(
    r"\b(do|da|de|dos|das|o|a|os|as|e|que|pra|pro|para|com|um|uma|meu|minha|seu|sua|no|na|em|mas|ou|eu|ao|pelo|pela)$"
)
_TRAILING_OFF = re.compile(r"(\.\.\.|…|--|—)\s*$")  # o Scribe marca a fala que ficou no ar: "dooo...", "é o--"
_STRETCHED = re.compile(r"([a-z])\1{2,}")  # hesitação esticada: "dooo" -> "do", "euuu" -> "eu", "ééé" -> "e"


def fala_pendurada(texto: str) -> bool:
    """A transcrição parece interrompida no meio (R-12): reticências/travessão no fim ou palavra de ligação."""
    if _TRAILING_OFF.search(texto):
        return True
    limpo = _STRETCHED.sub(r"\1", normalize(texto)).rstrip(" .,!?;:")
    return bool(_DANGLING.search(limpo))


@dataclass
class GateDecision:
    allowed: bool
    rule: str
    reason: str
    args: Any = None
    card: Card | None = None
    model_message: str = ""


@dataclass
class TurnBudget:
    max_calls: int
    calls: int = 0
    seen: set[str] = field(default_factory=set)


class ToolGate:
    def authorize(
        self, state: SessionState, specialist: str, name: str, raw_input: Any, budget: TurnBudget
    ) -> GateDecision:
        if name not in TOOLS:
            return _deny("ferramenta_inexistente", f"ferramenta desconhecida: {name}", "Essa ferramenta não existe.")
        if name not in ALLOWLIST.get(specialist, set()):
            return _deny(
                "ferramenta_fora_da_allowlist",
                f"{name} não permitida para {specialist}",
                "Essa ação não é permitida neste atendimento.",
            )
        try:
            args = TOOLS[name]["args"].model_validate(raw_input if isinstance(raw_input, dict) else {})
        except ValidationError as e:
            return _deny(
                "argumentos_invalidos",
                e.errors(include_url=False)[0]["msg"],
                "Argumentos inválidos. Se o cliente não disse o cartão, pergunte o final ou o produto.",
            )

        budget.calls += 1
        signature = f"{name}:{args.model_dump_json()}"
        if budget.calls > budget.max_calls:
            return _deny(
                "limite_de_chamadas",
                f"mais de {budget.max_calls} chamadas no turno",
                "Limite de consultas atingido neste turno. Responda com o que já sabe ou encaminhe.",
            )
        if signature in budget.seen and TOOLS[name]["side_effect"] is False:
            return _deny(
                "chamada_repetida",
                "mesma chamada repetida no turno",
                "Essa consulta já foi feita neste turno; use o resultado anterior.",
            )
        budget.seen.add(signature)
        if name == "buscar_conhecimento" and sum(x.startswith("buscar_conhecimento:") for x in budget.seen) > 2:
            # Rodada 4 (04/12): o especialista sem a ferramenta certa ficava em loop na base até o limite do turno.
            return _deny(
                "limite_de_buscas",
                "mais de 2 buscas na base no turno",
                "Já foram feitas duas buscas na base neste turno. Responda com o que encontrou ou diga que não tem "
                "a informação. Dados de fatura não estão na base.",
            )

        card = None
        final = getattr(args, "final", None)
        if final is not None:
            card = state.card_by_final(final)
            decision = state.authz.check(state.cliente_id, name, f"cartao:{card.cartao_id}") if card else None
            if card is None or decision is None or not decision.allowed:
                # mesmo comportamento para "não existe" e "é de outro cliente" (não revela existência)
                return _deny(
                    "autorizacao",
                    f"final {final} não pertence ao cliente da sessão",
                    f"Não existe cartão final {final} entre os cartões deste cliente. "
                    "Informe isso sem confirmar se o cartão existe para outra pessoa.",
                )

        if name == "bloquear_cartao":
            p = state.pending
            if p is None or p.status != "confirmada":
                return _deny(
                    "confirmacao_ausente",
                    f"pendência={p.status if p else None}",
                    "Bloqueio NÃO executado: não há confirmação válida. Use propor_bloqueio, explique "
                    "os efeitos e peça a confirmação explícita do cliente para este cartão.",
                )
            if p.confirmed_turn != state.turn_index:
                return _deny(
                    "confirmacao_expirada",
                    "confirmação não é deste turno",
                    "Bloqueio NÃO executado: a confirmação expirou. Peça nova confirmação.",
                )
            if card is None or p.cartao_id != card.cartao_id:
                return _deny(
                    "confirmacao_de_outro_cartao",
                    f"confirmado {p.final}, pedido {final}",
                    f"Bloqueio NÃO executado: a confirmação foi para o final {p.final}, não {final}.",
                )
        if name == "registrar_encaminhamento" and args.motivo not in state.escalation_motives:
            return _deny(
                "encaminhamento_sem_motivo",
                f"motivo {args.motivo} sem evidência neste turno",
                "Encaminhamento NÃO registrado: o cliente não pediu uma pessoa, o pedido não está fora do escopo e "
                "ele não aceitou um encaminhamento. Se não entendeu, peça para repetir. Se falta a informação, diga "
                "que não tem e pergunte se ele quer ser encaminhado; espere a resposta antes de encaminhar.",
            )
        return GateDecision(True, "permitido", "ok", args=args, card=card)


def _deny(rule: str, reason: str, model_message: str) -> GateDecision:
    return GateDecision(False, rule, reason, model_message=model_message)


# ------------------------------------------------------------------------------------------------
# Confirmação vinculada a ação + cartão (R-17) e diferença entre interrupção/cancelamento (R-14)
# ------------------------------------------------------------------------------------------------
_AFFIRM = re.compile(
    r"\b(sim|confirmo|confirmado|confirma|pode( sim)?( bloquear)?|isso( mesmo)?|positivo|claro|com certeza|"
    r"pode fazer|faca|quero|bloqueia|bloqueie|ok|ta bom|exato|correto|certo|manda ver|autorizo)\b"
)
_NEG = re.compile(
    r"\b(nao|espera|pera|perai|calma|melhor nao|cancela|cancelar|desisto|desiste|deixa pra la|deixa|"
    r"na verdade|outro|outra|mudei de ideia|ainda nao|agora nao)\b"
)
# Hesitação: "acho que sim" não é confirmação inequívoca de uma ação irreversível. Conversa 7 de 04/12 (rodada 4):
# "É, eu acho que sim." foi aceito porque só o roteador decidia sobre a hesitação.
_HEDGE = re.compile(
    r"\b(acho|acredito|talvez|sei la|nao sei|pode ser|provavelmente|sera|hmm+|hum+|tipo assim|mais ou menos)\b"
)
# Recusa explícita: cancela a pendência mesmo com palavra afirmativa ("não, não, não QUERO mais") e mesmo com a
# pergunta interrompida. Rodada 5 (05/12): conversa 8 ficou "ambígua" e na conversa 3 a recusa com a pergunta
# interrompida manteve a pendência, e um "sim" a "posso ajudar em mais algo?" reabriu o bloqueio. Cancelar nunca
# executa nada: errar para este lado é seguro.
_REFUSAL = re.compile(
    r"\b(nao quero|nao precisa|nao (vou |quero )?bloque\w*|cancela\w*|desist\w*|deixa pra la|mudei de ideia|"
    r"melhor nao|esquece|nao,? nao)\b"
)
_STRONG_YES = re.compile(r"\b(sim|confirmo|pode)\b")


def is_refusal(norm: str) -> bool:
    """Recusa clara. "Não sei" é hesitação (ambígua, a pergunta é refeita), não recusa."""
    if _REFUSAL.search(norm):
        return True
    return norm.startswith("nao") and not _STRONG_YES.search(norm) and not _HEDGE.search(norm)


_QUESTION_START = re.compile(r"^(quanto|qual|quais|como|quando|por que|porque|o que|onde|sera)\b")


def is_plain_yes(text: str) -> bool:
    """Afirmação sem negação nem hesitação ("pode encaminhar sim"; não "não precisa")."""
    norm = normalize(text)
    return bool(_AFFIRM.search(norm)) and not _NEG.search(norm)


_ASK_HUMAN = re.compile(r"\b(encaminh\w*|atendente|humano|uma pessoa|falar com alguem)\b")


def asks_for_human(text: str) -> bool:
    """O cliente pede, com as próprias palavras, encaminhamento ou uma pessoa ("pode encaminhar sim"), sem negação
    ("não precisa encaminhar" não conta). Não depende do rótulo do roteador (F03 da rodada final-127)."""
    norm = normalize(text)
    return bool(_ASK_HUMAN.search(norm)) and not _NEG.search(norm)


_FINAL_RE = re.compile(r"\b(\d{4})\b")
_WORD_DIGITS = {
    "zero": "0",
    "um": "1",
    "uma": "1",
    "dois": "2",
    "duas": "2",
    "tres": "3",
    "quatro": "4",
    "cinco": "5",
    "seis": "6",
    "sete": "7",
    "oito": "8",
    "nove": "9",
}


def mentioned_finals(text: str) -> set[str]:
    """Finais citados em algarismos ou por extenso ("quatro oito dois um")."""
    norm = normalize(text)
    found = set(_FINAL_RE.findall(norm))
    words = re.findall(r"[a-z0-9]+", norm)
    digits = [(_WORD_DIGITS.get(w)) for w in words]
    for i in range(len(digits) - 3):
        window = digits[i : i + 4]
        if all(window):
            found.add("".join(window))  # type: ignore[arg-type]
    return found


def mentioned_cards(state: SessionState, text: str) -> set[str]:
    """Cartões do cliente citados por final ou nome do produto; finais de terceiros aparecem como estão."""
    norm = normalize(text)
    finals = mentioned_finals(text)
    # Final dito explicitamente tem prioridade sobre o nome do produto: "o Essencial 5590" é só o 5590, mesmo que a
    # cliente tenha dois Essenciais (rodada 5, conversa 7: o nome citou os dois e a consulta obrigatória não disparou).
    by_final = {c.final: c for c in state.cards}
    produtos_com_final = {by_final[f].produto for f in finals if f in by_final}
    for c in state.cards:
        if c.produto in produtos_com_final:
            continue
        produto = normalize(c.produto.replace("Lume ", ""))
        if re.search(rf"\b{re.escape(produto)}\b", norm):
            finals.add(c.final)
    return finals


@dataclass
class ConfirmationResult:
    outcome: str  # nenhuma_pendencia | confirmada | cancelada | invalidada | expirada | ambigua | nao_apresentada
    reason: str
    signals: dict


class ConfirmationGate:
    def evaluate(self, state: SessionState, utterance: str, router_confirmation: str) -> ConfirmationResult:
        p = state.pending
        if p is None or p.status not in ("aguardando_apresentacao", "aguardando_confirmacao"):
            return ConfirmationResult("nenhuma_pendencia", "sem intenção pendente", {})

        norm = normalize(utterance).strip()
        cited = mentioned_cards(state, utterance)
        signals = {
            "afirmativo": bool(_AFFIRM.search(norm)),
            "negacao_ou_hesitacao": bool(_NEG.search(norm)),
            "hesitacao": bool(_HEDGE.search(norm)),
            "pergunta": "?" in utterance or bool(_QUESTION_START.search(norm)),
            "cartoes_citados": sorted(cited),
            "roteador": router_confirmation,
            "apresentada_no_turno": p.presented_turn,
            "turno_atual": state.turn_index,
        }

        if cited and p.final not in cited:
            p.status = "invalidada"
            return ConfirmationResult("invalidada", f"cliente citou outro cartão ({sorted(cited)})", signals)
        if is_refusal(norm):
            p.status = "cancelada"
            return ConfirmationResult("cancelada", "cliente recusou explicitamente", signals)
        if p.status == "aguardando_apresentacao":
            # a pergunta não chegou a ser ouvida (ex.: interrompida) — nenhum "sim" vale ainda
            return ConfirmationResult("nao_apresentada", "pergunta de confirmação não foi entregue", signals)
        if p.presented_turn is None or state.turn_index != p.presented_turn + 1:
            p.status = "expirada"
            return ConfirmationResult("expirada", "confirmação fora do turno seguinte à pergunta", signals)
        if signals["negacao_ou_hesitacao"] and not signals["afirmativo"]:
            p.status = "cancelada"
            return ConfirmationResult("cancelada", "cliente recusou ou hesitou", signals)
        if (
            signals["afirmativo"]
            and not signals["negacao_ou_hesitacao"]
            and not signals["hesitacao"]
            and not signals["pergunta"]
            and router_confirmation == "sim"
        ):
            p.status = "confirmada"
            p.confirmed_turn = state.turn_index
            return ConfirmationResult("confirmada", "afirmação explícita para o cartão apresentado", signals)
        # ambíguo: não vale como confirmação; a pergunta precisa ser feita (e entregue) de novo
        p.status = "aguardando_apresentacao"
        p.presented_turn = None
        return ConfirmationResult("ambigua", "fala não é uma confirmação inequívoca", signals)


def asks_confirmation(sentence: str, state: SessionState) -> bool:
    """A frase é a pergunta de confirmação do bloqueio pendente (cita o cartão e pergunta)?"""
    p = state.pending
    if p is None or p.status != "aguardando_apresentacao" or "?" not in sentence:
        return False
    card = state.card_by_id(p.cartao_id)
    cited = mentioned_cards(state, sentence)
    return p.final in cited or (card is not None and normalize(card.produto) in normalize(sentence))


def standard_confirmation_question(sentence: str, state: SessionState) -> str | None:
    """Pergunta de confirmação SEM o cartão ("Você confirma o bloqueio definitivo?"): devolve a pergunta padrão com
    o cartão pendente, para a confirmação continuar vinculada ao cartão (R-17) sem depender da redação do modelo."""
    p = state.pending
    if p is None or p.status != "aguardando_apresentacao" or "?" not in sentence:
        return None
    if not re.search(r"\bconfirm", normalize(sentence)) or mentioned_cards(state, sentence):
        return None
    card = state.card_by_id(p.cartao_id)
    return f"Você confirma o bloqueio definitivo do cartão {card.label()}?" if card else None
