"""Dados fictícios e reproduzíveis do banco simulado.

Ambiente exigido pelo enunciado (R-05): um cliente com dois cartões e outro com um cartão.
Regras usadas (mesmas da base de conhecimento KB-FAT-001):
- a referência da fatura é o mês do vencimento;
- fechamento = vencimento - 7 dias corridos;
- pagamento mínimo = 15% do total;
- situação calculada em relação à data de referência (REFERENCE_DATE).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlmodel import Session, SQLModel, create_engine, delete

from lume.bank.models import Cartao, Cliente, Encaminhamento, Fatura, Operacao

CLIENTES: list[dict] = [
    {"id": "C-100231", "nome": "Mariana Costa Ribeiro"},
    {"id": "C-100587", "nome": "Rafael Almeida Nunes"},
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
        s.commit()
    engine.dispose()
