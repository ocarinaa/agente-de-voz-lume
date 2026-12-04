"""Dados fictícios e reproduzíveis do banco simulado.

Ambiente exigido pelo enunciado (R-05): um cliente com dois cartões e outro com um cartão. Uma terceira cliente
(Helena, três cartões) cobre casos reais que os dois primeiros não têm: dois cartões do MESMO produto (só o final
os distingue), um cartão já bloqueado antes (com a operação e o protocolo de novembro) e uma fatura vencida sem
pagamento (a Lume não pode inventar multa nem juros).
Regras usadas (mesmas da base de conhecimento KB-FAT-001):
- a referência da fatura é o mês do vencimento;
- fechamento = vencimento - 7 dias corridos;
- pagamento mínimo = 15% do total;
- situação calculada em relação à data de referência (REFERENCE_DATE).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlmodel import Session, SQLModel, create_engine, delete

from lume.bank.models import Cartao, Cliente, Encaminhamento, Fatura, Operacao

CLIENTES: list[dict] = [
    {"id": "C-100231", "nome": "Mariana Costa Ribeiro"},
    {"id": "C-100587", "nome": "Rafael Almeida Nunes"},
    {"id": "C-100944", "nome": "Helena Duarte Siqueira"},
]

CARTOES: list[dict] = [
    {
        "id": "crd_7Q2M9X",
        "cliente_id": "C-100231",
        "produto": "Lume Platinum",
        "final": "4821",
        "bandeira": "Visa",
        "dia_vencimento": 10,
        "limite_centavos": 1_200_000,
    },
    {
        "id": "crd_3HK8PD",
        "cliente_id": "C-100231",
        "produto": "Lume Essencial",
        "final": "3307",
        "bandeira": "Mastercard",
        "dia_vencimento": 25,
        "limite_centavos": 350_000,
    },
    {
        "id": "crd_W5T1ZR",
        "cliente_id": "C-100587",
        "produto": "Lume Gold",
        "final": "1156",
        "bandeira": "Mastercard",
        "dia_vencimento": 15,
        "limite_centavos": 800_000,
    },
    {
        "id": "crd_K8R2LM",
        "cliente_id": "C-100944",
        "produto": "Lume Essencial",
        "final": "5590",
        "bandeira": "Visa",
        "dia_vencimento": 5,
        "limite_centavos": 250_000,
    },
    {
        "id": "crd_P3N7QV",
        "cliente_id": "C-100944",
        "produto": "Lume Essencial",
        "final": "8813",
        "bandeira": "Mastercard",
        "dia_vencimento": 12,
        "limite_centavos": 200_000,
        "status": "bloqueado",  # bloqueado em novembro (OPERACOES)
    },
    {
        "id": "crd_D6F4HT",
        "cliente_id": "C-100944",
        "produto": "Lume Platinum",
        "final": "7042",
        "bandeira": "Visa",
        "dia_vencimento": 20,
        "limite_centavos": 1_500_000,
    },
]

# Operação anterior ao ambiente de teste: o Essencial 8813 da Helena foi bloqueado em novembro.
OPERACOES: list[dict] = [
    {
        "id": "op_seed_8813",
        "tipo": "bloqueio",
        "cliente_id": "C-100944",
        "cartao_id": "crd_P3N7QV",
        "idempotency_key": "seed-bloqueio-8813-novembro",
        "motivo": "roubo",
        "status": "concluida",
        "protocolo": "LUM-20261118-402215",
        "criada_em": datetime(2026, 11, 18, 17, 2, 11, tzinfo=UTC),
        "concluida_em": datetime(2026, 11, 18, 17, 2, 12, tzinfo=UTC),
    },
]


@dataclass(frozen=True)
class _F:
    cartao_id: str
    referencia: str
    total: str
    paga: bool = False


# valores totais por fatura (R$). A situação aberta/fechada é derivada da data de referência.
FATURAS = [
    _F("crd_7Q2M9X", "2026-09", "1982.40", paga=True),
    _F("crd_7Q2M9X", "2026-10", "2115.73", paga=True),
    _F("crd_7Q2M9X", "2026-11", "1764.09", paga=True),
    _F("crd_7Q2M9X", "2026-12", "2347.85"),
    _F("crd_7Q2M9X", "2027-01", "486.30"),
    _F("crd_3HK8PD", "2026-09", "298.00", paga=True),
    _F("crd_3HK8PD", "2026-10", "412.50", paga=True),
    _F("crd_3HK8PD", "2026-11", "389.90", paga=True),
    _F("crd_3HK8PD", "2026-12", "157.40"),
    _F("crd_W5T1ZR", "2026-09", "3410.22", paga=True),
    _F("crd_W5T1ZR", "2026-10", "2987.65", paga=True),
    _F("crd_W5T1ZR", "2026-11", "3122.10", paga=True),
    _F("crd_W5T1ZR", "2026-12", "2650.33"),
    # Helena: a de novembro do Essencial 5590 venceu em 05/11 e NÃO foi paga (fica "fechada", já vencida)
    _F("crd_K8R2LM", "2026-10", "210.00", paga=True),
    _F("crd_K8R2LM", "2026-11", "318.45"),
    _F("crd_K8R2LM", "2026-12", "95.10"),
    _F("crd_K8R2LM", "2027-01", "42.80"),
    _F("crd_P3N7QV", "2026-10", "760.00", paga=True),
    _F("crd_P3N7QV", "2026-11", "512.30", paga=True),
    _F("crd_P3N7QV", "2026-12", "128.00"),  # cartão bloqueado ainda tem a fatura das compras anteriores
    _F("crd_D6F4HT", "2026-10", "5120.00", paga=True),
    _F("crd_D6F4HT", "2026-11", "4380.55", paga=True),
    _F("crd_D6F4HT", "2026-12", "6215.90"),
]


def _centavos(valor: str) -> int:
    return int((Decimal(valor) * 100).to_integral_value(ROUND_HALF_UP))


def _minimo(total_centavos: int) -> int:
    return int((Decimal(total_centavos) * Decimal("0.15")).to_integral_value(ROUND_HALF_UP))


def build_faturas(reference_date: date) -> list[Fatura]:
    por_id = {c["id"]: c for c in CARTOES}
    out: list[Fatura] = []
    for f in FATURAS:
        cartao = por_id[f.cartao_id]
        ano, mes = map(int, f.referencia.split("-"))
        venc = date(ano, mes, cartao["dia_vencimento"])
        fech = venc - timedelta(days=7)
        if f.paga:
            situacao = "paga"
        elif reference_date >= fech:
            situacao = "fechada"
        else:
            situacao = "aberta"
        total = _centavos(f.total)
        out.append(
            Fatura(
                id=f"fat_{f.cartao_id[-4:]}_{f.referencia.replace('-', '')}",
                cartao_id=f.cartao_id,
                referencia=f.referencia,
                fechamento=fech,
                vencimento=venc,
                valor_total_centavos=total,
                pagamento_minimo_centavos=None if situacao == "aberta" else _minimo(total),
                situacao=situacao,
            )
        )
    return out


def reset_database(db_url: str, reference_date: date) -> None:
    engine = create_engine(db_url)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        for model in (Operacao, Encaminhamento, Fatura, Cartao, Cliente):
            s.exec(delete(model))
        for c in CLIENTES:
            s.add(Cliente(**c))
        for c in CARTOES:
            s.add(Cartao(**c))
        for f in build_faturas(reference_date):
            s.add(f)
        for o in OPERACOES:
            s.add(Operacao(**o))
        s.commit()
    engine.dispose()
