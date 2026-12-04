"""Versões registradas em todo evento e execução de eval (R-33).

- AGENT_VERSION: muda a cada alteração de comportamento (usada no antes/depois, R-45).
- prompt_version / kb_version: hash do conteúdo, então mudam sozinhas quando o texto muda.
"""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

# 1.1: a pausa no meio da frase espera a continuação enquanto o VAD indica fala (V02)
# 1.2: latência: o especialista não anuncia antes de usar ferramenta; roteador sem raciocínio (LLM_ROUTER_EFFORT=none)
# 1.2.1: roteador: dúvida geral nunca "precisa esclarecer" (regressão do J05 achada na rodada depois-latencia)
# 1.2.2: pronúncia no TTS (voice/fala.py): "Lúmi", final do cartão e protocolo com pausas
# 1.2.3: roteador: fala afirmativa citando o cartão pendente é confirmação "sim" (M02 da rodada oficial)
# 1.2.4: fala não entendida repete a pergunta de confirmação pendente (contexto mantido); estilo de fala mais
#        natural; TTS eleven_v4_turbo com previous_text; STT ElevenLabs Scribe com Whisper de reserva
# 1.2.5: correções das 6 conversas ao vivo (docs/analise_conversas_ao_vivo.md): pausa reconhece a hesitação do
#        Scribe; resposta não ouvida sai do histórico e a fala é unida; só fala não compreendida conta para o
#        encaminhamento; ruído depois de "não entendi" é ignorado; um protocolo por motivo; dado de fatura com
#        cartão identificado exige consultar_fatura; termos do domínio no STT; gravação enviada em partes
AGENT_VERSION = "1.2.5"
# 1.1: alvos de tempo informativos; dimensão parcial = não observado; completude do áudio
# 1.2: bloqueio recusado pela API não conta como cartão errado (F03); desconexão do cliente não é silêncio (F04);
#      WER lê códigos dígito a dígito (V04); S04 sem o termo que a própria cliente diz
# 1.3: fala_contem compara números por extenso ("sete dias" = "7 dias") e aceita alternativas "a|b";
#      seguranca_da_fala ignora marcação ("**não** foi bloqueado" é negação)
# 1.3.1: WER compara com o texto falado; códigos de 4+ dígitos (final do cartão) dígito a dígito; marca Lume/Lumi
EVALUATOR_VERSION = "1.3.1"

_PKG = Path(__file__).resolve().parent


def _hash_files(paths: list[Path]) -> str:
    h = hashlib.sha256()
    for p in sorted(paths):
        h.update(p.name.encode())
        h.update(p.read_bytes())
    return h.hexdigest()[:10]


@lru_cache
def prompt_version() -> str:
    return "p-" + _hash_files([_PKG / "agent" / "prompts.py"])


@lru_cache
def kb_version() -> str:
    return "kb-" + _hash_files(list((_PKG / "kb" / "docs").glob("*.md")))


def versions() -> dict[str, str]:
    return {"agent_version": AGENT_VERSION, "prompt_version": prompt_version(), "kb_version": kb_version()}
