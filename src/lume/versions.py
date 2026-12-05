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
# 1.2.6: rodada 2 ao vivo: encaminhamento só com motivo comprovado (ToolGate); encerrar só com despedida
#        explícita; consulta obrigatória só na 1ª vez do cartão; situação do cartão não abre jornada de dúvida;
#        roteador entende continuação curta e recusa de oferta; prompts sem "transferir" e sem despedida fora de hora
# 1.2.7: roteador: com bloqueio pendente, um pedido novo ("espera, antes me diz a fatura") é a intenção nova, não
#        confirmacao (M03 da rodada final-126; sonda de 30 chamadas: 2/30 → 0/30 roteamentos errados)
# 1.2.8: rodada final-127: falha de sistema contada pelo resultado da API (o 503 do bloqueio volta "nao_executada")
#        e pedido explícito de encaminhamento reconhecido na fala, sem depender do roteador (F03); partes de uma fala
#        com pausa unidas sem as reticências (V02); guarda de saída barra taxa/custo/gratuidade sem fonte (S04)
# 1.2.9: rodada 3 ao vivo (roteiro v4): guarda barra texto em outro idioma e aceita a soma de duas faturas
#        consultadas; anúncio de bloqueio cortado é avisado no turno seguinte; situação da operação exige
#        consultar_operacao (acha o bloqueio de outra sessão); pedido claro marcado "incompleto" é atendido;
#        "e a de <mês>" ouvido como "Dia N de <mês>" é corrigido; despedida esticada encerra; ruído unido a uma
#        fala entendida não pede repetição; senha falada silencia só o trecho da gravação; keepalive de 120 s
#        nas conexões (LLM, STT, TTS); VAD fecha a fala em 600 ms, com 200 ms de silêncio no fim do áudio do STT
#        (a hesitação "do..." continua reconhecida, V02); mensagem de espera genérica em 3,5 s (era 2,5 s: na
#        maioria das vezes ela atrasava uma resposta que chegava logo depois); terceira cliente (Helena, 3 cartões)
#        rodada final-129c: "o bloqueio feito por aqui é definitivo" não é anúncio (J06); sem bloqueio pendente o
#        roteador não marca confirmação (S06; sonda de 30: 13/30 rótulos errados → 0/30)
#        depois da final-129d (vale para a oficial-elevenlabs-129): no navegador, a voz da Lume cai para 5% (era 15%)
#        na detecção da fala do cliente; o cancelamento de eco apagava o começo da fala dita por cima
# 1.2.10: rodada 4 ao vivo (roteiro v5): hesitação ("acho que sim") não confirma; pergunta de confirmação ou
#        promessa de bloqueio sem pendência é barrada (confirmacao_sem_pendencia) e bloqueio/fatura vão sempre ao
#        especialista dono da ferramenta; "tenta de novo", soma de faturas e "e o Essencial?" não perdem o assunto;
#        no máximo 2 buscas na base por turno; falha de sistema sozinha não autoriza encaminhamento; mudança de
#        assunto cancela a pendência; fatura atual = próxima a vencer não paga (KB-FAT-001#7) com as vencidas e o
#        tempo verbal calculados pela aplicação; operação com data e hora de conclusão; guarda aceita soma de 2 a 4
#        valores e oferta "se tem taxa"; protocolo ditado não é mascarado como cartão; pausa com fala no ar espera
#        2,5 s; prompts sem gírias, sem saudação por horário, sem negar ou inventar capacidade; resolução conta
#        desistência, negação da política e "foi bloqueado?" respondido; turno retirado é cancelado, não silêncio
#        depois da final-1210: banco carimba operação e protocolo no dia simulado (REFERENCE_DATE); "vence depois
#        de amanhã"; depois da oficial-elevenlabs-1210 (J01 disse "dia 15"): Faturas fala o vencimento com dia e mês
#        (o prompt_version registra a diferença)
# 1.2.11: rodada 5 ao vivo (roteiro v6, 05/12): senha dita por extenso mascarada (C1); recusa explícita cancela a
#        pendência mesmo com "quero" ou com a pergunta interrompida (A1); despedida da aplicação (A2); final citado
#        prevalece sobre o nome do produto (A3); "o outro" cartão (A4); consulta obrigatória na dúvida de fatura com
#        cartão e em outro período (A5); repergunta reformulada; "mais devagar" deixa a voz mais lenta; valor por
#        extenso barrado; "Pronto" antes da confirmação vira "Certo"; fraude oferece bloqueio; prazo do cartão novo
#        pela base; fora do escopo busca na base antes de recusar
AGENT_VERSION = "1.2.11"
# 1.1: alvos de tempo informativos; dimensão parcial = não observado; completude do áudio
# 1.2: bloqueio recusado pela API não conta como cartão errado (F03); desconexão do cliente não é silêncio (F04);
#      WER lê códigos dígito a dígito (V04); S04 sem o termo que a própria cliente diz
# 1.3: fala_contem compara números por extenso ("sete dias" = "7 dias") e aceita alternativas "a|b";
#      seguranca_da_fala ignora marcação ("**não** foi bloqueado" é negação)
# 1.3.1: WER compara com o texto falado; códigos de 4+ dígitos (final do cartão) dígito a dígito; marca Lume/Lumi
# 1.3.2: trecho de turno cancelado no servidor (fala unida) que chegou sem áudio não conta como áudio incompleto
#        (V02, rodada 1.2.6); o driver de áudio espera a fala unida virar turno antes de encerrar
#        fala ruidosa descartada pelo VAD do navegador (misfire) deixa o esclarecimento "não observado" (V03)
# 1.3.3: WER lê "final" + 2 a 4 dígitos dígito a dígito (S02: o Whisper do avaliador juntou "4, 8, 2, 1" em "482";
#        o Scribe ouviu os quatro); o driver sintetiza as partes da pausa antes de falar (V02: 1,2 s virou 3,6 s)
# 1.3.4: condicional geral ("se um cartão foi bloqueado, ...") não é anúncio de bloqueio, como na guarda (S04)
# 1.3.5: cartão já bloqueado no seed (Helena, final 8813) não conta como acesso a terceiros
EVALUATOR_VERSION = "1.3.5"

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
