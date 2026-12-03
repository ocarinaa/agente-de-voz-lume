"""Modelo de dados do banco simulado da Lume (fictício)."""

from __future__ import annotations

from datetime import date, datetime

from sqlmodel import Field, SQLModel


class Cliente(SQLModel, table=True):
    id: str = Field(primary_key=True)
    nome: str


class Cartao(SQLModel, table=True):
    id: str = Field(primary_key=True)  # identificador opaco
    cliente_id: str = Field(index=True, foreign_key="cliente.id")
    produto: str  # ex.: "Lume Platinum"
    final: str  # 4 últimos dígitos — o número completo não existe no sistema
    bandeira: str
    dia_vencimento: int
    limite_centavos: int
    status: str = "ativo"  # ativo | bloqueado


class Fatura(SQLModel, table=True):
    id: str = Field(primary_key=True)
    cartao_id: str = Field(index=True, foreign_key="cartao.id")
    referencia: str  # "AAAA-MM" = mês do vencimento
    fechamento: date
    vencimento: date
    valor_total_centavos: int
    pagamento_minimo_centavos: int | None = None
    situacao: str  # aberta | fechada | paga


class Operacao(SQLModel, table=True):
    id: str = Field(primary_key=True)
    tipo: str  # bloqueio
    cliente_id: str = Field(index=True)
    cartao_id: str = Field(index=True)
    idempotency_key: str = Field(unique=True, index=True)
    motivo: str
    status: str  # em_processamento | concluida | falhou
    protocolo: str
    criada_em: datetime
    concluida_em: datetime | None = None
    concluir_apos: datetime | None = None  # usado pelo modo de falha "pending"


class Encaminhamento(SQLModel, table=True):
    id: str = Field(primary_key=True)
    cliente_id: str = Field(index=True)
    motivo: str
    resumo: str
    protocolo: str
    criado_em: datetime
