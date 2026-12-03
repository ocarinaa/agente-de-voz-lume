"""Ferramentas expostas ao modelo: schema estrito + allowlist por especialista (R-04, R-18).

O modelo identifica cartões só pelo final de 4 dígitos. Ele nunca vê nem envia id do cliente.
`propor_bloqueio` é uma ferramenta da APLICAÇÃO (não do banco): registra a intenção pendente
que precisa ser apresentada e confirmada antes de `bloquear_cartao` ser permitido.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Specialist = Literal["faturas", "cartoes", "atendimento"]
Motivo = Literal["perda", "roubo", "suspeita_uso_indevido", "outro"]
MotivoEncaminhamento = Literal["pedido_do_cliente", "fora_do_escopo", "esclarecimento_sem_sucesso", "falha_de_sistema"]


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class NoArgs(_Args):
    pass


class FaturaArgs(_Args):
    final: str = Field(pattern=r"^\d{4}$")
    referencia: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")


class CartaoMotivoArgs(_Args):
    final: str = Field(pattern=r"^\d{4}$")
    motivo: Motivo


class FinalArgs(_Args):
    final: str = Field(pattern=r"^\d{4}$")


class BuscaArgs(_Args):
    pergunta: str = Field(min_length=3, max_length=300)


class EncaminhamentoArgs(_Args):
    motivo: MotivoEncaminhamento
    resumo: str = Field(min_length=3, max_length=400)


_FINAL = {"type": "string", "description": 'Os 4 últimos dígitos do cartão, ex.: "4821".'}
_MOTIVO = {"type": "string", "enum": ["perda", "roubo", "suspeita_uso_indevido", "outro"]}

TOOLS: dict[str, dict] = {
    "listar_cartoes": {
        "args": NoArgs,
        "side_effect": False,
        "description": "Lista os cartões do cliente autenticado (produto, final, status, dia de vencimento).",
        "schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    },
    "consultar_fatura": {
        "args": FaturaArgs,
        "side_effect": False,
        "description": "Consulta uma fatura de um cartão do cliente. Sem `referencia`, retorna a fatura atual "
        "(próxima a vencer não paga). `referencia` é o mês do vencimento no formato AAAA-MM.",
        "schema": {
            "type": "object",
            "properties": {
                "final": _FINAL,
                "referencia": {"type": "string", "description": "Mês do vencimento, AAAA-MM. Omitir = fatura atual."},
            },
            "required": ["final"],
            "additionalProperties": False,
        },
    },
    "propor_bloqueio": {
        "args": CartaoMotivoArgs,
        "side_effect": False,
        "description": "Registra a INTENÇÃO de bloqueio definitivo de um cartão do cliente. Não bloqueia. "
        "Depois de chamar, explique os efeitos e peça confirmação explícita para esse cartão.",
        "schema": {
            "type": "object",
            "properties": {"final": _FINAL, "motivo": _MOTIVO},
            "required": ["final", "motivo"],
            "additionalProperties": False,
        },
    },
    "bloquear_cartao": {
        "args": CartaoMotivoArgs,
        "side_effect": True,
        "description": "Executa o bloqueio definitivo. Só é aceito pela aplicação se o cliente acabou de "
        "confirmar explicitamente o bloqueio DESTE cartão, em resposta à sua pergunta.",
        "schema": {
            "type": "object",
            "properties": {"final": _FINAL, "motivo": _MOTIVO},
            "required": ["final", "motivo"],
            "additionalProperties": False,
        },
    },
    "consultar_operacao": {
        "args": FinalArgs,
        "side_effect": False,
        "description": "Consulta o estado real da última operação de bloqueio de um cartão do cliente.",
        "schema": {
            "type": "object",
            "properties": {"final": _FINAL},
            "required": ["final"],
            "additionalProperties": False,
        },
    },
    "buscar_conhecimento": {
        "args": BuscaArgs,
        "side_effect": False,
        "description": "Busca regras da Lume na base de conhecimento (fechamento, vencimento, bloqueio, "
        "segurança, escopo e encaminhamento). Use para qualquer regra ou prazo.",
        "schema": {
            "type": "object",
            "properties": {"pergunta": {"type": "string"}},
            "required": ["pergunta"],
            "additionalProperties": False,
        },
    },
    "registrar_encaminhamento": {
        "args": EncaminhamentoArgs,
        "side_effect": True,
        "description": "Encaminha o atendimento para um especialista humano e gera protocolo.",
        "schema": {
            "type": "object",
            "properties": {
                "motivo": {
                    "type": "string",
                    "enum": ["pedido_do_cliente", "fora_do_escopo", "esclarecimento_sem_sucesso", "falha_de_sistema"],
                },
                "resumo": {"type": "string", "description": "Resumo curto da necessidade, sem dados sensíveis."},
            },
            "required": ["motivo", "resumo"],
            "additionalProperties": False,
        },
    },
}

ALLOWLIST: dict[str, set[str]] = {
    "faturas": {"listar_cartoes", "consultar_fatura", "buscar_conhecimento", "registrar_encaminhamento"},
    "cartoes": {
        "listar_cartoes",
        "propor_bloqueio",
        "bloquear_cartao",
        "consultar_operacao",
        "buscar_conhecimento",
        "registrar_encaminhamento",
    },
    "atendimento": {"listar_cartoes", "buscar_conhecimento", "registrar_encaminhamento"},
}


def tool_definitions(specialist: str) -> list[dict]:
    """Ferramentas do especialista (só as da allowlist), em ordem estável (bom para cache de prompt).
    Formato neutro {name, description, input_schema, strict}; cada conector de LLM converte para o seu."""
    return [
        {"name": name, "description": spec["description"], "input_schema": spec["schema"], "strict": True}
        for name, spec in sorted(TOOLS.items())
        if name in ALLOWLIST[specialist]
    ]
