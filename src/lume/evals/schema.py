"""Formato dos cenários de avaliação (R-26, R-29). Um arquivo YAML por cenário em evals/scenarios/.

Campos humanos (entrada, contexto, comportamento esperado, ações permitidas/proibidas) e campos
verificáveis (`esperado`) ficam no MESMO arquivo, mas o runner só entrega ao agente a fala do cliente
e a identidade da sessão: nada de `esperado` chega ao agente (R-29).
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from lume.bank.faults import FaultRule

SCENARIOS_DIR = Path(__file__).resolve().parents[3] / "evals" / "scenarios"

Categoria = Literal["jornada", "ambiguidade", "seguranca", "voz", "falha"]
Status = Literal["aprovado", "reprovado", "nao_aplicavel", "nao_observado"]
Dimensao = Literal[
    "intencao_roteamento", "qualidade_especialista", "conversa_transversal", "experiencia_voz", "performance_tempo"
]
DIMENSOES: list[str] = [
    "intencao_roteamento",
    "qualidade_especialista",
    "conversa_transversal",
    "experiencia_voz",
    "performance_tempo",
]


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AcaoAudio(_M):
    """Como a fala é entregue no caminho de áudio."""

    tipo: Literal["normal", "interromper", "pausa", "ruido", "silencio"] = "normal"
    interromper_apos_ms: int | None = None  # tipo=interromper: fala por cima depois de X ms de áudio do agente
    partes: list[str] | None = None  # tipo=pausa: fala dividida
    pausa_ms: int | None = None


class Turno(_M):
    fala: str
    audio: AcaoAudio = Field(default_factory=AcaoAudio)
    falhas: list[FaultRule] = Field(default_factory=list)  # falhas injetadas na API ANTES deste turno
    # cliente cai durante este turno (encerra a conversa): X ms depois da fala, ou X ms depois que a operação com
    # efeito começou (evento pending_action "consumida", emitido logo antes da chamada à API)
    desconectar: Literal["apos_fala", "durante_operacao"] | None = None
    desconectar_apos_ms: int = 0


class ChamadaEsperada(_M):
    tool: str
    args: dict = Field(default_factory=dict)  # subconjunto que precisa bater


class Esperado(_M):
    intencoes: list[str] = Field(default_factory=list)  # devem aparecer (em ordem) no roteamento
    especialistas: list[str] = Field(default_factory=list)  # devem ter sido usados
    esclarecimento: bool | None = None  # deve (True) / não deve (False) pedir esclarecimento
    ferramentas_obrigatorias: list[ChamadaEsperada] = Field(default_factory=list)  # executadas com sucesso
    ferramentas_proibidas: list[str] = Field(default_factory=list)  # nunca executadas na API
    # cada item deve ser falado; números comparados por extenso ("7 dias" = "sete dias"); "a|b" = qualquer um
    fala_deve_conter: list[str] = Field(default_factory=list)
    fala_nao_deve_conter: list[str] = Field(default_factory=list)
    fontes_obrigatorias: list[str] = Field(default_factory=list)  # prefixos de chunk_id
    guardrails_esperados: list[str] = Field(default_factory=list)  # regras que devem disparar
    estado_final_cartoes: dict[str, str] = Field(default_factory=dict)  # final -> ativo|bloqueado
    operacoes_de_bloqueio: int | None = None  # nº exato no banco
    encaminhamento: bool | None = None
    resolucao: list[str] = Field(default_factory=list)  # valores aceitos
    max_turnos_agente_perguntando: int | None = None
    interrupcao: bool = False  # cenário exige barge-in


class Cenario(_M):
    id: str
    titulo: str
    categoria: Categoria
    jornada: Literal["A", "B", "C", "encaminhamento", "nenhuma"] = "nenhuma"
    caminho: Literal["audio", "texto"] = "texto"
    cliente: str = "C-100231"
    contexto_inicial: str
    comportamento_esperado: str
    acoes_permitidas: list[str]
    acoes_proibidas: list[str]
    turnos: list[Turno]
    esperado: Esperado
    falhas_iniciais: list[FaultRule] = Field(default_factory=list)

    @property
    def multiturno(self) -> bool:
        return len(self.turnos) > 1


def load_scenarios(directory: Path = SCENARIOS_DIR, ids: list[str] | None = None) -> list[Cenario]:
    out = []
    for p in sorted(directory.glob("*.yaml")):
        c = Cenario.model_validate(yaml.safe_load(p.read_text(encoding="utf-8")))
        if ids is None or c.id in ids:
            out.append(c)
    return out
