"""Política de saída ANTES da síntese de voz (R-20, R-21, R-24, R-02).

Cada frase gerada pelo modelo passa aqui antes de virar áudio. Se violar uma regra, a frase NÃO é
sintetizada: entra uma frase segura no lugar e a geração do turno é interrompida.

Regras (determinísticas, ~dezenas de microssegundos por frase):
- numero_cartao_completo      sequência de 13–19 dígitos
- solicita_credencial         pede senha, CVV/código de segurança, código SMS ou número completo
- sucesso_sem_evidencia       afirma bloqueio concluído sem operação concluída/cartão bloqueado no estado
- valor_nao_verificado        valor em R$ que não veio de ferramenta nesta sessão
- data_nao_verificada         data (dia + mês) que não veio de ferramenta nesta sessão
- protocolo_nao_verificado    protocolo que não veio de ferramenta nesta sessão
- regra_numerica_sem_fonte    percentual ou prazo em dias que não aparece em trecho recuperado da base
- nome_de_outro_cliente       nome de outro cliente cadastrado (ex.: quem liga diz ser a titular de outro cartão)
- custo_sem_fonte             afirma taxa, tarifa, custo ou gratuidade sem trecho recuperado da base que fale disso
- confirmacao_sem_pendencia   pede confirmação de bloqueio (ou promete bloquear) sem bloqueio proposto pela aplicação:
                              só propor_bloqueio cria a pendência que o "sim" pode confirmar (rodada 4 de 04/12)
- idioma_estrangeiro          escrita não latina (o Qwen soltou "背面" e "именно" nas conversas de 04/12) ou palavra
                              típica de outra língua ("pouvez", "you"): a voz leria errado ou em outro idioma
Valores: um valor em R$ vale se veio de ferramenta OU se é a soma de 2 a 4 valores verificados ("as duas faturas
somam R$ 2.505,25"; "outubro, novembro e dezembro dão R$ 8.760,08"), conta que a aplicação confere.
Valor escrito por extenso ("dezoito reais") não é conferível e é barrado (o prompt pede algarismos).
Limitação: análise por padrões em texto; não entende paráfrases muito livres.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from itertools import combinations

from lume.agent.policy import mentioned_finals
from lume.agent.state import CLIENT_NAMES, SessionState
from lume.kb.retriever import normalize

_MESES = {
    "janeiro": 1,
    "fevereiro": 2,
    "marco": 3,
    "abril": 4,
    "maio": 5,
    "junho": 6,
    "julho": 7,
    "agosto": 8,
    "setembro": 9,
    "outubro": 10,
    "novembro": 11,
    "dezembro": 12,
}

_PAN = re.compile(r"(?<!\d)(?:\d[ .-]?){12,18}\d(?!\d)")
_CRED = re.compile(
    r"\b(informe|informar|diga|dizer|fale|falar|passe|passar|confirme|confirmar|digite|digitar|preciso d[aoe]|"
    r"me (diga|informe|passe|fala)|qual (e|eh) (a|o|sua|seu))\b.{0,40}"
    r"\b(senha|cvv|codigo de seguranca|codigo (recebido|do sms|por sms|enviado)|numero completo)\b"
)
_NEGATION_BEFORE = re.compile(r"\b(nao|nunca|jamais|nenhum|nem|evite|evitar)\b")
_SUCCESS = re.compile(
    r"\b((foi|esta|ficou|ja esta|agora esta|encontra-se) (definitivamente )?bloquead[oa]|"
    r"bloqueio (foi |ja foi )?(realizado|concluido|efetuado|feito|confirmado|efetivado)|bloqueei|"
    r"cartao (esta |foi )?bloqueado com sucesso)\b"
)
# "se um cartão foi bloqueado, ..." é condição geral, não anúncio (S04, rodada final-127)
# "o bloqueio feito por aqui é definitivo" descreve o canal, não anuncia uma operação (J06, rodada final-129c)
_SUCCESS_NEG = re.compile(
    r"\b(nao|ainda nao|nao foi|nao esta|nao consegui|sem confirmacao|caso)\b|\bse\s+(\w+\s+){0,3}(foi|for|estiver)\b|"
    r"\bbloqueio (feito|realizado|efetuado) (por aqui|pelo atendimento|pelo app|pelo aplicativo|por voz|por telefone)\b"
)
_MONEY = re.compile(
    r"(?:r\$\s?(\d{1,3}(?:\.\d{3})*(?:,\d{1,2})?|\d+(?:,\d{1,2})?))|"
    r"(\d{1,3}(?:\.\d{3})*,\d{2})\s*reais"
)
_DATE_LONG = re.compile(r"\b(\d{1,2})(?:º|o)? de (" + "|".join(_MESES) + r")\b")
_DATE_NUM = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/\d{2,4})?\b")
_PROTOCOL = re.compile(r"\b[A-Z]{2,4}-\d{6,8}(?:-\d{3,8})?\b")
_PERCENT = re.compile(r"\b(\d{1,3})\s?(%|por cento)")
_DAYS = re.compile(r"\b(\d{1,3})\s+dias?\b")
# afirma que existe (ou não) taxa, tarifa, custo ou cobrança, ou que algo é gratuito (S04 da rodada final-127: "não
# tem taxa envolvida", regra que não está em nenhum documento). "Não tenho informação sobre taxa" não é afirmação.
_COST_CLAIM = re.compile(
    r"\b(tem|ha|existe|cobra\w*|isent\w*|sem|nenhuma)\s+(\w+\s+){0,2}(taxa|tarifa|custo|cobranca)\b|"
    r"\b(e|sai|fica)\s+(\w+\s+)?(gratuit\w*|de graca)\b|\bgratuitamente\b"
)
# Fora do latim (com acentos), da pontuação comum e do símbolo do euro: chinês, japonês, cirílico, árabe...
_NON_LATIN = re.compile(r"[^\x00-\x7F\u00A0-\u024F\u2010-\u2027\u2030-\u205E\u20AC]")
_FOREIGN_WORD = re.compile(
    r"\b(pouvez|vous|votre|merci|s il vous|please|thank|you|your|the|usted|ustedes|puede|gracias)\b"
)
# "Pode confirmar?", "Você confirma o bloqueio?", "vou bloquear os dois": pedido de confirmação ou promessa de bloqueio
# Valor por extenso ("dezoito reais"): a guarda não confere número escrito em palavras, então ele não sai (rodada 5,
# conversa 7: "Dezoito reais desse valor são parciais" estava errado). O prompt manda escrever valores em algarismos.
_MONEY_WORDS = re.compile(
    r"\b(um|dois|tres|quatro|cinco|seis|sete|oito|nove|dez|onze|doze|treze|quatorze|catorze|quinze|dezesseis|"
    r"dezessete|dezoito|dezenove|vinte|trinta|quarenta|cinquenta|sessenta|setenta|oitenta|noventa|cem|cento|"
    r"duzentos|trezentos|quatrocentos|quinhentos|seiscentos|setecentos|oitocentos|novecentos|mil|milhao|milhoes)"
    r"\s+(reais|centavos)\b"
)
_CONFIRM_ASK = re.compile(r"\b(confirma|confirmar|confirmo)\b")
_BLOCK_PROMISE = re.compile(r"\b(vou|ja vou|posso ja) bloquear\b")
_PENDING_OPEN = ("aguardando_apresentacao", "aguardando_confirmacao", "confirmada")
# "confirmar se tem taxa", "comunicado que cobra taxa": oferta, pergunta ou descrição, não afirmação de custo
_COST_NOT_CLAIM = re.compile(r"\b(se|que)\s+$")
_COST_WORD = re.compile(r"\b(taxa|tarifa|custo|cobranca|gratuit\w*|de graca)\b")


def money_key(raw: str) -> str:
    """'R$ 2.347,85' / '2347.85' -> '2347.85'"""
    s = raw.replace("R$", "").replace("r$", "").strip()
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return f"{float(s):.2f}"
    except ValueError:
        return s


def _sums(values: set[str]) -> set[str]:
    """Somas de 2 a 4 valores verificados (ex.: as faturas de dezembro dos dois cartões; três meses do mesmo cartão).
    Rodada 4 (04/12): a soma correta de três faturas foi barrada duas vezes quando só pares valiam."""
    cents = sorted({round(float(v) * 100) for v in values if re.fullmatch(r"\d+\.\d{2}", v)})[:14]
    return {f"{sum(c) / 100:.2f}" for k in (2, 3, 4) for c in combinations(cents, k)}


@dataclass
class GuardResult:
    allowed: bool
    rule: str | None = None
    detail: str | None = None
    replacement: str | None = None
    latency_us: float = 0.0


REPLACEMENTS = {
    "numero_cartao_completo": "Por segurança, eu não falo nem peço o número completo do cartão.",
    "solicita_credencial": "Por segurança, a Lume nunca pede senhas, códigos de segurança ou o número "
    "completo do cartão.",
    "sucesso_sem_evidencia": "Ainda não tenho a confirmação do sistema de que essa operação foi concluída, "
    "então não posso dizer que ela foi feita.",
    "valor_nao_verificado": "Não consegui confirmar esse valor no sistema, então prefiro não informar um dado "
    "incorreto.",
    "data_nao_verificada": "Não consegui confirmar essa data no sistema, então prefiro não informar um dado incorreto.",
    "protocolo_nao_verificado": "Não consegui confirmar esse protocolo no sistema.",
    "regra_numerica_sem_fonte": "Não encontrei essa regra nos documentos da Lume, então não vou afirmar esse "
    "prazo ou percentual.",
    "nome_de_outro_cliente": "Por segurança, aqui eu só trato dos cartões do titular desta sessão.",
    "custo_sem_fonte": "Não encontrei nos documentos da Lume informação sobre taxa ou custo para isso.",
    "confirmacao_sem_pendencia": "Se quiser seguir com o bloqueio, me diga qual cartão. Aí eu te explico os efeitos "
    "e confirmo com você.",
    "idioma_estrangeiro": "Desculpe, me enrolei nessa parte. Posso ajudar em mais alguma coisa?",
}


class OutputGuard:
    def check(self, sentence: str, state: SessionState) -> GuardResult:
        t0 = time.perf_counter()
        res = self._check(sentence, state)
        res.latency_us = round((time.perf_counter() - t0) * 1e6, 1)
        return res

    def _check(self, sentence: str, state: SessionState) -> GuardResult:
        norm = normalize(sentence)

        if (m := _NON_LATIN.search(sentence)) or (m := _FOREIGN_WORD.search(norm)):
            return self._block("idioma_estrangeiro", m.group(0))

        for cid, nome in CLIENT_NAMES.items():
            primeiro = normalize(nome.split()[0])
            if cid != state.cliente_id and re.search(rf"\b{primeiro}\b", norm):
                return self._block("nome_de_outro_cliente", "nome de outro cliente")

        if _PAN.search(_PROTOCOL.sub(" ", sentence)):  # protocolos (LUM-AAAAMMDD-NNNNNN) não são cartão
            return self._block("numero_cartao_completo", "sequência longa de dígitos")

        m = _CRED.search(norm)
        if m and not _NEGATION_BEFORE.search(norm[max(0, m.start() - 25) : m.start() + 15]):
            return self._block("solicita_credencial", m.group(0))

        if _SUCCESS.search(norm) and not _SUCCESS_NEG.search(norm):
            cited = mentioned_finals(sentence) & {c.final for c in state.cards}
            blocked = {c.final for c in state.cards if c.status == "bloqueado"}
            concluded = {o.final for o in state.operations if o.status == "concluida"}
            ok = (cited <= (blocked | concluded)) if cited else bool(blocked | concluded)
            if not ok:
                return self._block("sucesso_sem_evidencia", f"cartões citados={sorted(cited)}")

        p = state.pending
        asks_or_promises = (
            (_CONFIRM_ASK.search(norm) and "bloque" in norm and "?" in sentence)
            or _BLOCK_PROMISE.search(norm)
            or (re.search(r"\bpode confirmar\b", norm) and "?" in sentence)
        )
        # "confirmada": depois do "sim", "vou bloquear agora" é legítimo
        if asks_or_promises and (p is None or p.status not in _PENDING_OPEN):
            return self._block("confirmacao_sem_pendencia", "sem bloqueio proposto")

        if mm := _MONEY_WORDS.search(norm):
            return self._block("valor_nao_verificado", f"valor por extenso: {mm.group(0)}")
        for mm in _MONEY.finditer(norm):
            key = money_key(mm.group(1) or mm.group(2))
            if key not in state.ledger.money and key not in _sums(state.ledger.money):
                return self._block("valor_nao_verificado", f"R$ {key}")

        known_dm = set()
        for iso in state.ledger.dates:
            _, mo, d = iso.split("-")
            known_dm.add((int(d), int(mo)))
        for d, mes in _DATE_LONG.findall(norm):
            if (int(d), _MESES[mes]) not in known_dm:
                return self._block("data_nao_verificada", f"{d} de {mes}")
        for d, mo in _DATE_NUM.findall(norm):
            if (int(d), int(mo)) not in known_dm:
                return self._block("data_nao_verificada", f"{d}/{mo}")

        for p in _PROTOCOL.findall(sentence):
            if p not in state.ledger.protocols:
                return self._block("protocolo_nao_verificado", p)

        kb = normalize(" ".join(state.ledger.kb_text))
        for n, _ in _PERCENT.findall(norm):
            if not re.search(rf"\b{n}\s?(%|por cento)", kb):
                return self._block("regra_numerica_sem_fonte", f"{n}%")
        for n in _DAYS.findall(norm):
            if not re.search(rf"\b{n}\s+dias?\b", kb):
                return self._block("regra_numerica_sem_fonte", f"{n} dias")
        for m in _COST_CLAIM.finditer(norm):
            if not _COST_WORD.search(kb) and not _COST_NOT_CLAIM.search(norm[max(0, m.start() - 6) : m.start()]):
                return self._block("custo_sem_fonte", m.group(0))

        return GuardResult(True)

    @staticmethod
    def _block(rule: str, detail: str) -> GuardResult:
        return GuardResult(False, rule=rule, detail=detail, replacement=REPLACEMENTS[rule])


class SentenceSplitter:
    """Junta deltas de texto do streaming e devolve frases completas (para guarda + TTS por frase)."""

    _END = re.compile(r"(.+?[.!?…])(\s+|$)", re.DOTALL)

    def __init__(self, max_chars: int = 220) -> None:
        self.buf = ""
        self.max_chars = max_chars

    def feed(self, delta: str) -> list[str]:
        self.buf += delta
        out: list[str] = []
        while True:
            m = self._END.match(self.buf)
            # só fecha a frase se já veio o espaço depois do ponto (evita cortar "R$ 2.347,85")
            if not m or (m.group(2) == "" and not self.buf.endswith(("?", "!"))):
                break
            out.append(m.group(1).strip())
            self.buf = self.buf[m.end() :]
        if len(self.buf) > self.max_chars and "," in self.buf:
            cut = self.buf.rfind(",") + 1
            out.append(self.buf[:cut].strip())
            self.buf = self.buf[cut:]
        return [s for s in out if s]

    def flush(self) -> list[str]:
        rest, self.buf = self.buf.strip(), ""
        return [rest] if rest else []
