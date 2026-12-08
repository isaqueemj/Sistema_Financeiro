# Caminho: core/ia.py
import os
import io
import re
import json
import time
import difflib
import unicodedata
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from collections import defaultdict
import requests
from dotenv import load_dotenv
from sqlalchemy import text

try:
    from groq import Groq
except Exception:
    Groq = None

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from core.database import (
    SessionLocal,
    registrar_transacao,
    obter_resumo_financeiro,
    listar_historico_mensagens,
    listar_transacoes,
    criar_renda_fixa,
    listar_rendas_fixas,
    atualizar_renda_fixa,
    remover_renda_fixa,
    criar_gasto_fixo,
    listar_gastos_fixos,
    atualizar_gasto_fixo,
    remover_gasto_fixo,
    salvar_teto_gasto,
    listar_tetos_gastos,
    excluir_teto_gasto
)

load_dotenv()

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
MODELO_GROQ = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()

_CACHE_ANTI_DUPLICACAO = {}
# Memória de contexto por usuário para completar ações em 2 turnos
# (ex: "dá pra comprar pizza" -> pergunta o valor -> usuário responde "50" -> registra)
_CONTEXTO_PENDENTE_USUARIO = {}
_TTL_CONTEXTO_PENDENTE = 600.0  # 10 minutos

MOEDAS_ESTRANGEIRAS_REGEX = re.compile(
    r"(\bUSD\b|\bEUR\b|\bGBP\b|\bARS\b|\bPYG\b|d[óo]lar|d[óo]lares|euro|euros|libra|pesos|guaranis|US\$|€|£)",
    re.IGNORECASE
)

# Regex prioritário para impedir que "apague 26" vire despesa
COMANDO_EXCLUSAO_REGEX = re.compile(
    r"^(?:apague|apagar|apaga|excluir|exclua|exclui|deletar|delete|deleta|remover|remova|remove)\b",
    re.IGNORECASE
)

CATEGORIAS_OFICIAIS = [
    "Alimentação", "Transporte", "Moradia", "Lazer",
    "Saúde", "Educação", "Vestuário", "Salário", "Renda Extra", "Outros"
]

CATEGORIAS_RECEITA = ("Salário", "Renda Extra")
CATEGORIAS_DESPESA = tuple(c for c in CATEGORIAS_OFICIAIS if c not in CATEGORIAS_RECEITA)

# [FIX #6] Dicionário ampliado: marcas/redes de fast-food, apps de delivery, erros comuns e
# separação clara entre "Salário" (renda recorrente do emprego) e "Renda Extra" (esporádica).
# "pagamento" e "vale" foram REMOVIDOS de Salário: eram genéricos demais ("vale a pena",
# "me pagaram") e jogavam receitas esporádicas em Salário (IDs 24, 28, 29).
MAPA_CATEGORIAS = {
    "Alimentação": [
        "alimentacao", "alimentação", "mercado", "supermercado", "padaria", "padoca", "lanche", "lanchonete",
        "restaurante", "rodizio", "rodízio", "ifood", "rappi", "aiqfome", "ze delivery", "zé delivery", "delivery",
        "pizza", "pizzaria", "hamburguer", "hambúrguer", "hamburgueria", "burger", "mc donalds", "mcdonalds",
        "mcdonald's", "mc donald's", "mcdonald", "mequi", "méqui", "burger king", "bk", "subway", "kfc", "habibs",
        "habib's", "giraffas", "bobs", "bob's", "spoleto", "outback", "starbucks", "coco bambu", "madero",
        "sushi", "temaki", "japones", "japonês", "açaí", "acai", "sorvete", "sorveteria", "churrasco",
        "churrascaria", "pastel", "pastelaria", "salgado", "coxinha", "marmita", "marmitex", "comida", "almoço",
        "almoco", "janta", "jantar", "café", "cafe", "cafeteria", "açougue", "acougue", "feira", "hortifruti",
        "sacolão", "sacolao", "quitanda", "atacadão", "atacadao", "assaí", "assai", "carrefour", "doceria", "bolo",
        "pão", "pao", "refrigerante"
    ],
    "Transporte": [
        "transporte", "uber", "99", "99pop", "taxi", "táxi", "gasolina", "etanol", "álcool", "alcool", "diesel",
        "combustível", "combustivel", "ônibus", "onibus", "metrô", "metro", "trem", "passagem", "bilhete",
        "estacionamento", "pedágio", "pedagio", "oficina", "mecânico", "mecanico", "pneu", "posto", "ipva",
        "licenciamento", "lava jato", "lavagem"
    ],
    "Moradia": [
        "moradia", "aluguel", "condomínio", "condominio", "luz", "energia", "água", "agua", "internet", "gás",
        "gas", "iptu", "diarista", "faxina"
    ],
    "Vestuário": [
        "vestuario", "vestuário", "camiseta", "camisa", "calça", "calca", "tênis", "tenis", "sapato", "roupa",
        "blusa", "jaqueta", "bermuda", "vestido", "saia", "boné", "bone", "chinelo", "relógio", "relogio",
        "óculos", "oculos", "loja"
    ],
    "Saúde": [
        "saude", "saúde", "farmácia", "farmacia", "drogaria", "remédio", "remedio", "médico", "medico", "consulta",
        "exame", "dentista", "academia", "psicólogo", "psicologo", "psicóloga", "psicologa", "terapia",
        "hospital", "vacina", "fisioterapia", "plano de saúde", "plano de saude"
    ],
    "Educação": [
        "educacao", "educação", "faculdade", "curso", "livro", "livraria", "apostila", "mensalidade", "material",
        "udc", "escola", "aula", "inglês", "ingles", "udemy", "alura"
    ],
    "Lazer": [
        "lazer", "cinema", "show", "ingresso", "teatro", "viagem", "passeio", "bar", "barzinho", "balada", "festa",
        "cerveja", "chopp", "chope", "happy hour", "jogo", "game", "steam", "streaming", "netflix", "spotify",
        "disney", "hbo", "prime video", "parque", "praia"
    ],
    "Salário": [
        "salário", "salario", "holerite", "contracheque", "adiantamento", "décimo terceiro", "decimo terceiro",
        "13º", "13o", "férias", "ferias", "pró-labore", "pro labore", "pro-labore", "plr", "bolsa", "estágio",
        "estagio"
    ],
    "Renda Extra": [
        "freela", "freelance", "frila", "bico", "venda", "vendi", "pix", "pix recebido", "rendimento", "rendeu",
        "dividendo", "juros", "bônus", "bonus", "comissão", "comissao", "aula particular", "aulas particulares",
        "aula", "gorjeta", "caixinha", "cashback", "reembolso", "estorno", "presente", "prêmio", "premio",
        "sorteio", "consultoria", "devendo", "devia", "dívida", "divida", "extra"
    ]
}


def _normalizar(texto: str) -> str:
    if not texto:
        return ""
    return "".join(
        c for c in unicodedata.normalize("NFD", str(texto).lower().strip())
        if unicodedata.category(c) != "Mn"
    )


def _ja_registrado_recentemente(usuario_id: int, tipo: str, valor: float, descricao: str, janela: float = 5.0) -> bool:
    agora = time.time()
    chave = (int(usuario_id), str(tipo).lower(), round(float(valor), 2), str(descricao).lower().strip())
    ultimo = _CACHE_ANTI_DUPLICACAO.get(chave)
    if ultimo and (agora - ultimo) < janela:
        return True
    _CACHE_ANTI_DUPLICACAO[chave] = agora
    return False


def _limpar_unidades_reais(texto: str) -> str:
    limpo = re.sub(r"\br\$\s*", " ", texto or "", flags=re.IGNORECASE)
    limpo = re.sub(r"\b(?:reais|real|contos?|pilas?|mangos?|merr[eé]is)\b", " ", limpo, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", limpo).strip()


def _normalizar_mesmo_tamanho(texto: str) -> str:
    """Remove acentos caractere a caractere, preservando o comprimento da string.
    Permite casar regex no texto normalizado e aplicar os spans no texto original."""
    saida = []
    for c in texto:
        base = unicodedata.normalize("NFD", c)
        saida.append(base[0] if base else c)
    return "".join(saida)


# =====================================================================================
# [FIX #5] NÚMEROS POR EXTENSO E GÍRIAS MONETÁRIAS
# =====================================================================================
_NUM_UNIDADES = {
    "zero": 0, "um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6,
    "sete": 7, "oito": 8, "nove": 9, "dez": 10, "onze": 11, "doze": 12, "treze": 13, "catorze": 14,
    "quatorze": 14, "quinze": 15, "dezesseis": 16, "dezasseis": 16, "dezessete": 17, "dezoito": 18, "dezenove": 19
}
_NUM_DEZENAS = {
    "vinte": 20, "trinta": 30, "quarenta": 40, "cinquenta": 50, "cincoenta": 50, "sessenta": 60,
    "setenta": 70, "oitenta": 80, "noventa": 90
}
_NUM_CENTENAS = {
    "cem": 100, "cento": 100, "duzentos": 200, "duzentas": 200, "trezentos": 300, "trezentas": 300,
    "quatrocentos": 400, "quatrocentas": 400, "quinhentos": 500, "quinhentas": 500, "seiscentos": 600,
    "seiscentas": 600, "setecentos": 700, "setecentas": 700, "oitocentos": 800, "oitocentas": 800,
    "novecentos": 900, "novecentas": 900
}
_NUM_PALAVRAS = {**_NUM_UNIDADES, **_NUM_DEZENAS, **_NUM_CENTENAS, "mil": 1000}
_RE_NUM_PALAVRA = "(?:" + "|".join(sorted(_NUM_PALAVRAS, key=len, reverse=True)) + ")"
_RE_SEQ_EXTENSO = re.compile(rf"\b{_RE_NUM_PALAVRA}(?:\s+(?:e\s+)?{_RE_NUM_PALAVRA})*\b")

# Gírias/unidades monetárias (texto já normalizado, sem acentos)
_RE_GIRIA_MOEDA = r"(?:reais|real|contos?|pilas?|mangos?|pratas?|paus?|merreis)"
_RE_MOEDA_APOS = re.compile(rf"^\s*(?:{_RE_GIRIA_MOEDA}|centavos?|mil)\b")
_RE_GATILHO_VALOR_ANTES = re.compile(
    r"(?:\b(?:gastei|paguei|recebi|ganhei|custou|custa|deu|foi|foram|de|por|pagaram|pagou|entrou)|r\$)\s*$"
)


def _valor_da_sequencia_extenso(tokens: list) -> int:
    total, atual = 0, 0
    for t in tokens:
        if t == "e":
            continue
        if t == "mil":
            atual = (atual or 1) * 1000
            total += atual
            atual = 0
        else:
            atual += _NUM_PALAVRAS[t]
    return total + atual


def _converter_extenso_em_digitos(texto_norm: str) -> str:
    """'gastei trinta reais' -> 'gastei 30 reais'; 'cento e vinte' -> '120'.
    Artigos soltos ('um lanche', 'uma camiseta') e quantidades pequenas ('duas pizzas')
    NÃO são convertidos, para não virarem valor monetário."""
    def _sub(m):
        tokens = [t for t in m.group(0).split() if t != "e"]
        valor = _valor_da_sequencia_extenso(tokens)
        depois = m.string[m.end():]
        antes = m.string[:m.start()]
        if (
            len(tokens) > 1
            or valor >= 20
            or _RE_MOEDA_APOS.match(depois)
            or (_RE_GATILHO_VALOR_ANTES.search(antes) and tokens[0] not in ("um", "uma"))
        ):
            return str(valor)
        return m.group(0)
    return _RE_SEQ_EXTENSO.sub(_sub, texto_norm)


def _arredondar_brl(valor):
    """Garante precisão DECIMAL(10,2) (ROUND_HALF_UP) antes de persistir."""
    try:
        dec = Decimal(str(valor).replace(",", ".")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError):
        return None
    return float(dec) if dec > 0 else None


def extrair_valor_monetario(texto: str):
    """Extrai o valor em BRL de dígitos ('89,90', '1.500,00', 'R$ 32'), extenso ('trinta reais',
    'cento e vinte', 'vinte e cinco reais e cinquenta centavos') e gírias ('50 conto', '80 pila')."""
    if not texto:
        return None
    t = _normalizar(texto)
    t = _converter_extenso_em_digitos(t)

    # "30 reais e 50 centavos" -> "30,50 reais" | "50 centavos" -> "0,50"
    t = re.sub(
        rf"(\d+)\s*{_RE_GIRIA_MOEDA}?\s+e\s+(\d{{1,2}})\s*centavos?\b",
        lambda m: f"{m.group(1)},{int(m.group(2)):02d} reais", t
    )
    t = re.sub(r"(?<![\d,.])(\d{1,2})\s*centavos?\b", lambda m: f"0,{int(m.group(1)):02d} reais", t)
    # "trinta e cinco reais e cinquenta" (fala coloquial) -> "35,50 reais"
    t = re.sub(
        rf"(\d+)\s*(?:reais|real)\s+e\s+(\d{{1,2}})\b(?!\s*(?:[.,]\d|{_RE_GIRIA_MOEDA}|mil|centavos?))",
        lambda m: f"{m.group(1)},{int(m.group(2)):02d} reais", t
    )

    # Remove números que NÃO são valores: dias, IDs, horários, datas, ordinais e o app "99"
    t = re.sub(r"(?:todo\s+dia|vencimento\s+dia|vence\s+dia|no\s+dia|dia)\s+\d{1,2}\b", " ", t)
    t = re.sub(r"\b(?:id|item|registro|numero|#)\s*#?\d+\b|#\d+", " ", t)
    t = re.sub(r"\b\d{1,2}:\d{2}\b|\b\d{1,2}h\d{0,2}\b|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b", " ", t)
    t = re.sub(r"\b\d+\s*[º°ª]|\b13o\b", " ", t)
    t = re.sub(r"\b(?:no|pelo|do|o)\s+99(?:pop)?\b(?!\s*(?:[.,]\d|" + _RE_GIRIA_MOEDA + r"))|\b99pop\b", " ", t)

    # Separador de milhar (1.500,00 -> 1500,00) e multiplicadores (2 mil, 1,5 mil, 3k)
    while re.search(r"(\d)\.(\d{3})(?!\d)", t):
        t = re.sub(r"(\d)\.(\d{3})(?!\d)", r"\1\2", t)
    t = re.sub(
        r"(\d+(?:[.,]\d+)?)\s*(?:mil\b|k\b)",
        lambda m: str(Decimal(m.group(1).replace(",", ".")) * 1000), t
    )

    num = r"\d+(?:[.,]\d{1,2})?"
    # Prioridade 1: número acompanhado de marcador monetário (R$, reais, conto, pila...)
    com_moeda = re.findall(rf"r\$\s*({num})|({num})\s*{_RE_GIRIA_MOEDA}\b", t)
    candidatos = [a or b for a, b in com_moeda]
    # Prioridade 2: último número da frase (comportamento já validado)
    if not candidatos:
        candidatos = re.findall(rf"({num})", t)
    if not candidatos:
        return None
    return _arredondar_brl(candidatos[-1])


def extrair_dia_do_mes(texto: str):
    match = re.search(r"(?:todo\s+dia|vencimento\s+dia|no\s+dia|dia)\s+(\d{1,2})\b", texto or "", flags=re.IGNORECASE)
    if match:
        dia = int(match.group(1))
        if 1 <= dia <= 31:
            return dia
    return None


# =====================================================================================
# [FIX #2 / #3 / #4 / #6] DETECTORES DETERMINÍSTICOS DE INTENÇÃO (texto normalizado)
# =====================================================================================
_RE_VIABILIDADE = re.compile(
    r"\b(?:da\s+(?:pra|para)|posso|poderia|consigo|conseguiria|vale\s+a\s+pena|compensa|sera\s+que|"
    r"tenho\s+(?:grana|dinheiro|saldo|condicoes)|cabe\s+no\s+(?:meu\s+)?(?:orcamento|bolso)|"
    r"devo\s+(?:comprar|gastar|pedir|pegar|pagar)|rola\s+(?:comprar|pedir|gastar|pegar)|"
    r"seria\s+(?:bom|ok|tranquilo|viavel)|e\s+viavel|ta\s+de\s+boa)\b"
)
_RE_INTERROGATIVO_INICIO = re.compile(
    r"^(?:quanto|quanta|qual|quais|como|onde|quando|por\s*que|sera|posso|consigo|devo|da\s+pra|vale|e\s+se)\b"
)
_RE_PEDIDO_GRAFICO = re.compile(
    r"\b(?:graficos?|relatorio\s+visual|resumo\s+visual|evolucao\s+do\s+(?:meu\s+)?saldo)\b"
)
# "me pagaram" / "pagaram-me" = ENTRADA; "paguei" / "gastei" = SAÍDA
_RE_RECEITA = re.compile(
    r"\b(?:me\s+(?:pagaram|pagou|pagam|paga|mandaram|mandou|transferiram|transferiu|enviaram|enviou|deram|deu|"
    r"devolveram|devolveu|depositaram|depositou|reembolsaram|reembolsou|pixaram|pixou)|"
    r"(?:pagaram|pagou|mandaram|transferiram|depositaram|devolveram)(?:\s*-\s*|\s+)(?:me|pra\s+mim|para\s+mim)|"
    r"recebi|recebemos|recebo|ganhei|ganhamos|ganho|entrou|entraram|vendi|vendemos|lucrei|faturei|rendeu|"
    r"pix\s+recebido|caiu\s+(?:o\s+|meu\s+|um\s+|na\s+)?(?:pix|salario|dinheiro|pagamento|grana|conta|deposito))\b"
)
_RE_DESPESA = re.compile(
    r"\b(?:paguei|pagamos|pago|gastei|gastamos|comprei|compramos|pedi|pedimos|mandei|enviei|transferi|"
    r"torrei|almocei|jantei|lanchei|abasteci|assinei|doei|emprestei|custou|custaram)\b"
)
_RE_RECORRENCIA_FORTE = re.compile(
    r"\b(?:todo\s+mes|todos\s+os\s+meses|todo\s+dia\s+\d{1,2}|mensalmente|recorrente|"
    r"(?:despesa|gasto|conta|custo|renda|receita|entrada)s?\s+fix[ao]s?|fix[ao]\s+mensal|"
    r"vence\s+(?:todo\s+)?dia|vencimento\s+(?:todo\s+)?dia)\b"
)
_RE_RECORRENCIA_FRACA = re.compile(r"\b(?:mensal|por\s+mes|ao\s+mes|dia\s+\d{1,2})\b")
_RE_VERBO_PASSADO = re.compile(
    r"\b(?:paguei|pagamos|gastei|gastamos|comprei|compramos|recebi|recebemos|ganhei|ganhamos|torrei|"
    r"pedi|mandei|transferi|entrou|me\s+pagaram|me\s+pagou)\b"
)
_PALAVRAS_RECEITA_SEM_VERBO = (
    "salario", "freela", "freelance", "frila", "bonus", "comissao", "dividendo", "rendimento", "gorjeta",
    "cashback", "reembolso", "aula particular", "pix recebido", "holerite", "pro labore", "13o salario",
    "decimo terceiro", "adiantamento salarial"
)


def eh_mensagem_interrogativa(texto: str) -> bool:
    n = _normalizar(texto)
    return "?" in n or bool(_RE_INTERROGATIVO_INICIO.match(n))


def eh_pergunta_viabilidade(texto: str) -> bool:
    return bool(_RE_VIABILIDADE.search(_normalizar(texto)))


def pediu_grafico(texto: str) -> bool:
    """[FIX #4] Gráfico SOMENTE com pedido explícito. 'pizza'/'pizzaria' NUNCA disparam gráfico."""
    return bool(_RE_PEDIDO_GRAFICO.search(_normalizar(texto)))


def detectar_polaridade(texto: str):
    """[FIX #3] Retorna 'receita', 'despesa' ou None. Em caso de conflito, vence o primeiro verbo."""
    n = _normalizar(texto)
    m_rec = _RE_RECEITA.search(n)
    m_desp = _RE_DESPESA.search(n)
    if m_rec and not m_desp:
        return "receita"
    if m_desp and not m_rec:
        return "despesa"
    if m_rec and m_desp:
        return "receita" if m_rec.start() < m_desp.start() else "despesa"
    return None


def eh_cadastro_recorrente(texto: str) -> bool:
    """[FIX #6] Fixo = comando explícito de recorrência ('todo mês', 'despesa fixa', 'todo dia 10').
    'mensalidade' NÃO é recorrência; pagamento avulso no passado ('Paguei...') é variável."""
    n = _normalizar(texto)
    if _RE_RECORRENCIA_FORTE.search(n):
        return True
    return bool(_RE_RECORRENCIA_FRACA.search(n)) and not _RE_VERBO_PASSADO.search(n)


def _tem_palavra_receita(texto: str) -> bool:
    n = _normalizar(texto)
    return any(re.search(rf"\b{re.escape(p)}\b", n) for p in _PALAVRAS_RECEITA_SEM_VERBO)


# =====================================================================================
# [FIX #6] CATEGORIZAÇÃO SENSÍVEL AO TIPO + TOLERÂNCIA A ERROS DE DIGITAÇÃO
# =====================================================================================
def _vocabulario_fuzzy(categorias) -> dict:
    vocab = {}
    for cat in categorias:
        for p in MAPA_CATEGORIAS.get(cat, []):
            pn = _normalizar(p)
            if " " not in pn and len(pn) >= 5 and pn not in vocab:
                vocab[pn] = cat
    return vocab


def _keyword_presente(palavra: str, texto_norm: str) -> bool:
    return bool(re.search(rf"(?<!\w){re.escape(_normalizar(palavra))}(?!\w)", texto_norm))


def inferir_categoria(texto: str, tipo: str = "despesa") -> str:
    texto_norm = _normalizar(texto)
    padrao = "Renda Extra" if tipo == "receita" else "Outros"
    if not texto_norm:
        return padrao
    categorias = CATEGORIAS_RECEITA if tipo == "receita" else CATEGORIAS_DESPESA

    # 1. Nome oficial citado explicitamente (com limite de palavra: "prazer" não casa "lazer")
    for cat in categorias:
        if cat != "Outros" and re.search(rf"\b{re.escape(_normalizar(cat))}\b", texto_norm):
            return cat

    # 2. Palavras-chave / marcas (expressões compostas primeiro: "aula particular" antes de "aula")
    for cat in categorias:
        palavras = sorted(MAPA_CATEGORIAS.get(cat, []), key=lambda p: -len(p))
        if any(_keyword_presente(p, texto_norm) for p in palavras):
            return cat

    # 3. Tolerância a erros de digitação ("resturante" -> "restaurante")
    vocab = _vocabulario_fuzzy(categorias)
    for tok in re.findall(r"[a-z0-9']+", texto_norm):
        if len(tok) >= 5:
            match = difflib.get_close_matches(tok, vocab.keys(), n=1, cutoff=0.85)
            if match:
                return vocab[match[0]]
    return padrao


def _categoria_oficial(nome: str):
    alvo = _normalizar(nome)
    for cat in CATEGORIAS_OFICIAIS:
        if _normalizar(cat) == alvo:
            return cat
    return None


def _ajustar_categoria(categoria_llm: str, texto: str, descricao: str, tipo: str) -> str:
    cat = _categoria_oficial(categoria_llm or "")
    inferida = inferir_categoria(f"{descricao} {texto}", tipo)
    if tipo == "receita":
        # Salário só com evidência explícita (salário, holerite, adiantamento...). Resto = Renda Extra.
        if cat == "Salário" and inferida != "Salário":
            return "Renda Extra"
        return cat if cat in CATEGORIAS_RECEITA else inferida
    if cat not in CATEGORIAS_DESPESA or cat == "Outros":
        return inferida
    return cat


# =====================================================================================
# [FIX #1] LIMPEZA SEMÂNTICA DA DESCRIÇÃO
# =====================================================================================
_STOPWORDS_BORDA = {
    "de", "do", "da", "dos", "das", "no", "na", "nos", "nas", "em", "pro", "pra", "pros", "pras", "para",
    "por", "pelo", "pela", "com", "e", "o", "a", "os", "as", "um", "uma", "uns", "umas", "ao", "aos",
    "meu", "minha", "meus", "minhas", "via", "sobre", "num", "numa"
}
_TOKENS_RUIDO = {
    # verbos de transação / conversa
    "gastei", "gastamos", "gastar", "gasto", "paguei", "pagamos", "pago", "pagar", "paga", "comprei",
    "compramos", "compro", "comprar", "pedi", "pedimos", "pedir", "mandei", "enviei", "transferi", "fiz",
    "fizemos", "foi", "foram", "deu", "deram", "saiu", "sairam", "custou", "custaram", "custa", "torrei",
    "almocei", "jantei", "lanchei", "abasteci", "coloquei", "botei", "recebi", "recebemos", "recebo",
    "receber", "ganhei", "ganhamos", "ganho", "entrou", "entraram", "caiu", "cairam", "tive", "tivemos",
    "recebido", "recebida", "enviado", "enviada", "mandado",
    "rolou", "lancei", "lance", "lancar", "lanca", "registre", "registrar", "registra", "anota", "anote",
    "anotar", "cadastre", "cadastrar", "cadastra", "cadastrei", "adiciona", "adicione", "adicionar", "bota",
    "coloca", "vendi", "vendemos", "pegar", "peguei", "pagaram", "pagou",
    # metalinguagem financeira
    "despesa", "receita", "entrada", "saida", "lancamento", "transacao", "valor", "total",
    # pronomes, interjeições e conectivos soltos
    "eu", "me", "mim", "que", "cara", "mano", "vei", "tipo", "ai", "ne", "kkk", "kkkk", "rs", "haha",
    "meu", "minha", "meus", "minhas", "seu", "sua",
    "blz", "entao", "so", "ja", "ainda", "aqui", "la", "estava", "estavam", "tava", "tavam",
    # advérbios de tempo
    "hoje", "hj", "ontem", "anteontem", "agora", "agorinha", "cedo", "amanha", "sabado", "domingo",
    # gírias e unidades monetárias
    "reais", "real", "conto", "contos", "pila", "pilas", "mango", "mangos", "merreis", "centavo", "centavos",
}
_FRASES_RUIDO = [
    # recorrência / cadastro de fixos
    r"\btodo\s+dia\s+\d{1,2}\b", r"\btodos?\s+(?:os\s+)?mes(?:es)?\b", r"\bmensalmente\b",
    r"\b(?:vence|vencimento)\s+(?:todo\s+)?(?:dia\s+\d{1,2})?", r"\b(?:no\s+)?dia\s+\d{1,2}\b",
    r"\b(?:despesa|gasto|conta|custo|renda|receita|entrada)s?\s+fix[ao]s?\b", r"\bfix[ao]s?\b",
    r"\bmensal\b", r"\bpor\s+mes\b", r"\bao\s+mes\b", r"\brecorrente\b",
    # perguntas de viabilidade
    _RE_VIABILIDADE.pattern,
    # companhia ("com a galera", "com os amigos")
    r"\bcom\s+(?:a|o|os|as|meu|minha|meus|minhas|uns|umas|uma|um)?\s*(?:galera|turma|pessoal|amig[oa]s?|"
    r"familia|namorad[oa]|esposa|marido|criancas|filh[oa]s?|mae|pai|colegas?|parceir[oa]s?|mozao|amor|"
    r"gente|povo|crush|irmaos?|irmas?)\b",
    r"\ba\s+gente\b", r"\b(?:pra|para)\s+mim\b",
    # restos sintáticos de valor
    r"\b(?:no\s+)?valor\s+(?:de|total)\b", r"\bno\s+total\b", r"\bao\s+todo\b", r"\btotal\s+de\b",
    r"\be\s+(?:deu|foi|saiu|ficou|custou)\b", r"\b(?:deu|ficou|saiu)\s+(?:tudo|total)\b",
    # receita recebida de terceiros
    r"\bme\s+(?:pagaram|pagou|pagam|paga|mandaram|mandou|transferiram|transferiu|enviaram|enviou|deram|deu|"
    r"devolveram|devolveu|depositaram|depositou|reembolsaram|reembolsou|pixaram|pixou)\b",
    r"\b(?:pagaram|pagou|mandaram|transferiram|depositaram|devolveram)(?:\s*-\s*|\s+)me\b",
    r"\b(?:que\s+)?(?:estava|estavam|tava|tavam)?\s*(?:me\s+)?(?:devendo|devia|deviam)\b",
    # tempo composto
    r"\bontem\s+a\s+noite\b", r"\bhoje\s+(?:cedo|a\s+tarde|a\s+noite|de\s+manha)\b",
    r"\b(?:de|pela|na|a|essa|esta|nessa|nesta)\s+(?:manha|tarde|noite|madrugada|semana)\b", r"\bmais\s+cedo\b",
    r"\bagora\s+(?:pouco|ha\s+pouco|a\s+pouco)\b", r"\b(?:semana|mes|ano)\s+passad[oa]\b",
    r"\b(?:n[oa]|nest[ea]|ness[ea]|ultim[oa])\s+(?:segunda|terca|quarta|quinta|sexta|sabado|domingo)(?:[\s-]feira)?\b",
    r"\b(?:segunda|terca|quarta|quinta|sexta)[\s-]feira\b",
    # pix (vira "Pix recebido"/"Pix enviado" se nada mais sobrar)
    r"\b(?:um|uma|o|do|de)?\s*pix\b",
    # valores: R$, dígitos, extenso + gírias
    rf"(?:r\$\s*)?(?:\d+(?:[.,]\d+)*|{_RE_SEQ_EXTENSO.pattern})\s*(?:mil\b|k\b)?\s*(?:{_RE_GIRIA_MOEDA}\b|centavos?\b)?",
    r"r\$",
]
_RE_FRASES_RUIDO = [re.compile(p) for p in _FRASES_RUIDO]
_APPS_DELIVERY = {"ifood", "rappi", "aiqfome"}
_FORMAS_CANONICAS = {
    # marcas
    "ifood": "iFood", "uber": "Uber", "netflix": "Netflix", "spotify": "Spotify", "kfc": "KFC", "bk": "BK",
    "subway": "Subway", "python": "Python", "amazon": "Amazon", "shopee": "Shopee", "rappi": "Rappi",
    "habibs": "Habib's", "starbucks": "Starbucks", "outback": "Outback", "steam": "Steam", "udemy": "Udemy",
    "alura": "Alura", "pix": "Pix", "mequi": "McDonald's",
    # acentuação de termos frequentes digitados sem acento
    "bonus": "bônus", "comissao": "comissão", "salario": "salário", "onibus": "ônibus", "agua": "água",
    "farmacia": "farmácia", "remedio": "remédio", "medico": "médico", "almoco": "almoço", "acai": "açaí",
    "cafe": "café", "pedagio": "pedágio", "combustivel": "combustível", "oculos": "óculos",
    "relogio": "relógio", "tenis": "tênis", "calca": "calça", "cartao": "cartão", "condominio": "condomínio",
    "acougue": "açougue", "mecanico": "mecânico", "pao": "pão", "japones": "japonês", "ingles": "inglês",
    "saude": "saúde", "divida": "dívida", "premio": "prêmio", "sacolao": "sacolão", "hamburguer": "hambúrguer",
    "psicologo": "psicólogo", "psicologa": "psicóloga", "ferias": "férias", "estagio": "estágio",
    "manutencao": "manutenção", "taxi": "táxi", "credito": "crédito", "eletrica": "elétrica",
    "aniversario": "aniversário", "presente": "presente", "rodizio": "rodízio",
}
_FORMAS_COM_MINUSCULA_INICIAL = {"iFood"}


def _vocabulario_correcao() -> dict:
    vocab = {}
    for palavras in MAPA_CATEGORIAS.values():
        for p in palavras:
            pn = _normalizar(p)
            if " " not in pn and len(pn) >= 5 and pn.isalpha():
                vocab.setdefault(pn, p)
    return vocab


_VOCAB_CORRECAO = _vocabulario_correcao()


def _corrigir_token(token_orig: str, token_norm: str) -> str:
    if token_norm in _FORMAS_CANONICAS:
        if token_orig == token_norm or token_norm in ("ifood", "uber", "kfc", "bk", "python", "habibs", "mequi"):
            return _FORMAS_CANONICAS[token_norm]
        return token_orig
    if len(token_norm) >= 5 and token_norm.isalpha() and token_norm not in _VOCAB_CORRECAO:
        match = difflib.get_close_matches(token_norm, _VOCAB_CORRECAO.keys(), n=1, cutoff=0.85)
        # Corrige só erro de digitação real (não singulariza plurais: "camisetas" fica "camisetas")
        if match and not (match[0].startswith(token_norm) or token_norm.startswith(match[0])):
            corrigido = match[0]
            return _FORMAS_CANONICAS.get(corrigido, _VOCAB_CORRECAO[corrigido])
    return token_orig


def limpar_descricao(texto: str, tipo: str = "despesa", contexto: str = None) -> str:
    """Transforma a frase do usuário (ou a descrição do LLM) em um rótulo curto e capitalizado.
    Ex.: 'Foi 50 conto de gasolina no posto' -> 'Gasolina no posto';
         'Almocei no resturante e deu 28'   -> 'Restaurante';
         'Mandei um pix de 150 pro dentista' -> 'Dentista'.
    `contexto` = mensagem original (para regras de fallback quando nada sobra)."""
    original = (texto or "").strip()
    contexto_norm = _normalizar(contexto if contexto is not None else original)
    if not original:
        return ""

    baixo = original.lower()
    norm = _normalizar_mesmo_tamanho(baixo)
    if len(norm) != len(baixo):  # segurança: alinhamento de spans
        baixo = norm = _normalizar(original)

    chars_o, chars_n = list(baixo), list(norm)

    def _apagar(ini, fim):
        for i in range(ini, fim):
            chars_o[i] = " "
            chars_n[i] = " "

    for rx in _RE_FRASES_RUIDO:
        for m in rx.finditer("".join(chars_n)):
            _apagar(m.start(), m.end())

    # Pontuação vira espaço (mantém apóstrofo e hífen internos, ex.: "mcdonald's")
    for i, c in enumerate(chars_n):
        if not (c.isalnum() or c in "'-" or c.isspace()):
            _apagar(i, i + 1)

    toks_o = "".join(chars_o).split()
    toks_n = "".join(chars_n).split()
    pares = [
        (o.strip("'-"), n.strip("'-")) for o, n in zip(toks_o, toks_n)
        if n.strip("'-") and n.strip("'-") not in _TOKENS_RUIDO
    ]

    # Remove "no/na/pelo" imediatamente antes de apps de delivery ("lanche no ifood" -> "lanche ifood")
    filtrados = []
    for i, (o, n) in enumerate(pares):
        prox = pares[i + 1][1] if i + 1 < len(pares) else ""
        if n in ("no", "na", "pelo", "pela", "via", "do", "da") and prox in _APPS_DELIVERY:
            continue
        filtrados.append((o, n))

    # Colapsa stopwords consecutivas no meio da frase (mantém a última) e apara as bordas
    colapsados = []
    for o, n in filtrados:
        if colapsados and n in _STOPWORDS_BORDA and colapsados[-1][1] in _STOPWORDS_BORDA:
            colapsados[-1] = (o, n)
        else:
            colapsados.append((o, n))
    while colapsados and colapsados[0][1] in _STOPWORDS_BORDA:
        colapsados.pop(0)
    while colapsados and colapsados[-1][1] in _STOPWORDS_BORDA:
        colapsados.pop()

    palavras = [_corrigir_token(o, n) for o, n in colapsados][:8]
    desc = " ".join(palavras)
    desc = re.sub(r"\b(?:mc\s+)?mc\s*donald'?s?\b|\bmcdonald'?s?\b", "McDonald's", desc, flags=re.IGNORECASE)
    desc = re.sub(r"\bburger\s+king\b", "Burger King", desc, flags=re.IGNORECASE)
    desc = re.sub(r"\bz[eé]\s+delivery\b", "Zé Delivery", desc, flags=re.IGNORECASE)
    desc = re.sub(r"\buber\s+eats\b", "Uber Eats", desc, flags=re.IGNORECASE)
    desc = re.sub(r"\bmercado\s+livre\b", "Mercado Livre", desc, flags=re.IGNORECASE)
    desc = re.sub(r"\s+", " ", desc).strip()

    # Regras semânticas de fallback (quando a frase só tinha verbo/gíria/valor)
    if not desc or desc.lower() in ("divida", "dívida"):
        if tipo == "receita" and re.search(r"devend|\bdevia|\bdeviam|\bdivida", contexto_norm):
            desc = "Dívida recebida"
        elif re.search(r"\bpix\b", contexto_norm):
            desc = "Pix recebido" if tipo == "receita" else "Pix enviado"
        elif re.search(r"\balmocei\b", contexto_norm):
            desc = "Almoço"
        elif re.search(r"\bjantei\b", contexto_norm):
            desc = "Jantar"
        elif re.search(r"\blanchei\b", contexto_norm):
            desc = "Lanche"
        elif re.search(r"\babasteci\b", contexto_norm):
            desc = "Combustível"
        else:
            return ""
    elif tipo == "receita" and re.search(r"\bvend(?:i|emos)\b", contexto_norm) and not _normalizar(desc).startswith("venda"):
        desc = f"Venda de {desc}"

    if desc.split(" ", 1)[0] not in _FORMAS_COM_MINUSCULA_INICIAL:
        desc = desc[0].upper() + desc[1:]
    return desc[:60].strip()


def obter_cliente_groq():
    if not Groq or not GROQ_API_KEY or GROQ_API_KEY.startswith("cole_sua_chave"):
        return None
    try:
        return Groq(api_key=GROQ_API_KEY)
    except Exception:
        return None


# ==================== FUNÇÕES DE BANCO: EDIÇÃO, EXCLUSÃO E CONSULTAS ====================

def _buscar_item_fixo(lista_fixos: list, item_id: int = None, termo_busca: str = None):
    if item_id is not None:
        for f in lista_fixos:
            if int(f.get("id", -1)) == int(item_id):
                return f
    termo_norm = _normalizar(termo_busca or "")
    termo_norm = re.sub(
        r"\b(?:gastos?|despesas?|rendas?|receitas?|fixos?|fixas?|mensal|mensais|id|item|registro|numero|#)\b",
        " ",
        termo_norm
    ).strip()
    if termo_norm:
        for f in lista_fixos:
            desc_norm = _normalizar(f.get("descricao") or f.get("description") or "")
            cat_norm = _normalizar(f.get("categoria") or f.get("category") or "")
            if termo_norm in desc_norm or (desc_norm and desc_norm in termo_norm) or (cat_norm and termo_norm in cat_norm):
                return f
    return None


def excluir_item_fixo_por_termo_ou_id(
    usuario_id: int,
    item_id: int = None,
    termo_busca: str = None,
    tipo_fixo: str = None
) -> dict:
    """
    Exclui um Gasto Fixo ou Renda Fixa por ID ou nome (ex: 'Aluguel', 'Internet', 'Salário').
    tipo_fixo: 'gasto' | 'renda' | None (tenta gasto fixo e depois renda fixa).
    """
    ordens = ["gasto", "renda"] if tipo_fixo not in ("gasto", "renda") else [tipo_fixo]
    for t in ordens:
        lista = listar_gastos_fixos(usuario_id) if t == "gasto" else listar_rendas_fixas(usuario_id)
        alvo = _buscar_item_fixo(lista, item_id=item_id, termo_busca=termo_busca)
        if alvo:
            fid = int(alvo["id"])
            res = remover_gasto_fixo(usuario_id, fid) if t == "gasto" else remover_renda_fixa(usuario_id, fid)
            if res.get("sucesso"):
                return {
                    "sucesso": True,
                    "natureza": "gasto_fixo" if t == "gasto" else "renda_fixa",
                    "rotulo": "Gasto Fixo" if t == "gasto" else "Renda Fixa",
                    "id": fid,
                    "descricao": alvo.get("descricao") or alvo.get("description") or "Fixo",
                    "valor": float(alvo.get("valor") or alvo.get("amount") or 0.0),
                    "dia": int(alvo.get("dia") or alvo.get("dia_vencimento") or alvo.get("dia_recebimento") or 10)
                }
    alvo_str = f"#{item_id}" if item_id else f"'{termo_busca or ''}'"
    return {"sucesso": False, "erro": f"Não encontrei gasto ou renda fixa correspondente a {alvo_str}."}


def editar_item_fixo_existente(
    usuario_id: int,
    item_id: int = None,
    termo_busca: str = None,
    novo_valor: float = None,
    novo_dia: int = None,
    nova_descricao: str = None,
    tipo_fixo: str = None
) -> dict:
    """
    Edita o valor, dia de vencimento/recebimento ou descrição de um Gasto Fixo ou Renda Fixa.
    """
    ordens = ["gasto", "renda"] if tipo_fixo not in ("gasto", "renda") else [tipo_fixo]
    for t in ordens:
        lista = listar_gastos_fixos(usuario_id) if t == "gasto" else listar_rendas_fixas(usuario_id)
        alvo = _buscar_item_fixo(lista, item_id=item_id, termo_busca=termo_busca)
        if not alvo and len(lista) == 1 and tipo_fixo in ("gasto", "renda"):
            alvo = lista[0]
        if alvo:
            fid = int(alvo["id"])
            desc_antiga = alvo.get("descricao") or alvo.get("description") or "Fixo"
            val_antigo = float(alvo.get("valor") or alvo.get("amount") or 0.0)
            dia_antigo = int(alvo.get("dia") or alvo.get("dia_vencimento") or alvo.get("dia_recebimento") or 10)

            desc_nova = limpar_descricao(nova_descricao, "receita" if t == "renda" else "despesa") if nova_descricao else desc_antiga
            val_novo = float(novo_valor) if (novo_valor is not None and float(novo_valor) > 0) else val_antigo
            dia_novo = int(novo_dia) if (novo_dia is not None and 1 <= int(novo_dia) <= 31) else dia_antigo

            if t == "gasto":
                res = atualizar_gasto_fixo(
                    usuario_id, fid, descricao=desc_nova, valor=val_novo, dia_vencimento=dia_novo
                )
            else:
                res = atualizar_renda_fixa(
                    usuario_id, fid, descricao=desc_nova, valor=val_novo, dia_recebimento=dia_novo
                )
            if res.get("sucesso"):
                return {
                    "sucesso": True,
                    "natureza": "gasto_fixo" if t == "gasto" else "renda_fixa",
                    "rotulo": "Gasto Fixo" if t == "gasto" else "Renda Fixa",
                    "id": fid,
                    "descricao_antiga": desc_antiga,
                    "descricao": desc_nova,
                    "valor_antigo": val_antigo,
                    "valor": val_novo,
                    "dia_antigo": dia_antigo,
                    "dia": dia_novo,
                    "categoria": alvo.get("categoria") or ("Salário" if t == "renda" else "Fixas")
                }
    alvo_str = f"#{item_id}" if item_id else f"'{termo_busca or ''}'"
    return {"sucesso": False, "erro": f"Não encontrei gasto ou renda fixa correspondente a {alvo_str} para editar."}


def gerar_relatorio_fixos_texto(usuario_id: int, filtro: str = "ambos") -> str:
    """
    Lista os Gastos Fixos e/ou Rendas Fixas cadastrados quando o usuário pede
    'gasto fixo', 'meus gastos fixos', 'renda fixa', 'minhas rendas fixas' ou 'fixos'.
    """
    gastos = listar_gastos_fixos(usuario_id)
    rendas = listar_rendas_fixas(usuario_id)
    linhas = []

    filtro_norm = _normalizar(filtro or "ambos")
    mostrar_rendas = filtro_norm in ("ambos", "renda", "rendas", "receita", "receitas")
    mostrar_gastos = filtro_norm in ("ambos", "gasto", "gastos", "despesa", "despesas")
    if not mostrar_rendas and not mostrar_gastos:
        mostrar_rendas = True
        mostrar_gastos = True

    if mostrar_rendas:
        total_r = sum(float(r.get("valor") or r.get("amount") or 0.0) for r in rendas if r.get("ativo", True))
        linhas.append(f"💰 *RENDAS FIXAS MENSAIS (Total: R$ {total_r:.2f})*")
        if rendas:
            for r in rendas:
                desc = r.get("descricao") or r.get("description") or "Renda Fixa"
                val = float(r.get("valor") or r.get("amount") or 0.0)
                dia = int(r.get("dia") or r.get("dia_recebimento") or 5)
                linhas.append(f"  • *#{r.get('id')} {desc}* (Dia {dia}): R$ {val:.2f}")
        else:
            linhas.append("  Nenhuma renda fixa cadastrada.")

    if mostrar_rendas and mostrar_gastos:
        linhas.append("")

    if mostrar_gastos:
        total_g = sum(float(g.get("valor") or g.get("amount") or 0.0) for g in gastos if g.get("ativo", True))
        linhas.append(f"📌 *GASTOS FIXOS MENSAIS (Total: R$ {total_g:.2f})*")
        if gastos:
            for g in gastos:
                desc = g.get("descricao") or g.get("description") or "Gasto Fixo"
                val = float(g.get("valor") or g.get("amount") or 0.0)
                dia = int(g.get("dia") or g.get("dia_vencimento") or 10)
                linhas.append(f"  • *#{g.get('id')} {desc}* (Venc. dia {dia}): R$ {val:.2f}")
        else:
            linhas.append("  Nenhum gasto fixo cadastrado.")

    linhas.append(
        "\n💡 *Dica:* Para editar ou apagar, digite por exemplo: "
        "`editar gasto fixo aluguel para 1600` ou `apagar gasto fixo aluguel`."
    )
    return "\n".join(linhas)


def _detectar_escopo_fixo(texto: str):
    """Retorna 'gasto', 'renda', 'ambos' ou None se a mensagem menciona itens fixos."""
    n = _normalizar(texto)
    tem_gasto = bool(re.search(r"\b(?:gastos?|despesas?|contas?|custos?)\s+(?:(?:\w+\s+){0,2})?fix[oa]s?\b", n))
    tem_renda = bool(re.search(r"\b(?:rendas?|receitas?|entradas?|salarios?)\s+(?:(?:\w+\s+){0,2})?fix[oa]s?\b", n))
    if tem_gasto and tem_renda:
        return "ambos"
    if tem_gasto:
        return "gasto"
    if tem_renda:
        return "renda"
    if re.search(r"\bfix[oa]s?\b", n):
        return "ambos"
    return None


def excluir_transacao_por_termo_ou_id(usuario_id: int, transacao_id: int = None, termo_busca: str = None) -> dict:
    db = SessionLocal()
    try:
        registro = None
        if transacao_id is not None:
            registro = db.execute(
                text("""
                    SELECT id, descricao, valor, categoria, tipo
                    FROM transacoes
                    WHERE id = :tid AND usuario_id = :uid
                    LIMIT 1
                """),
                {"tid": int(transacao_id), "uid": int(usuario_id)}
            ).fetchone()

        if not registro and termo_busca:
            termo_limpo = _limpar_unidades_reais(termo_busca).strip().lower()
            registro = db.execute(
                text("""
                    SELECT id, descricao, valor, categoria, tipo
                    FROM transacoes
                    WHERE usuario_id = :uid AND (LOWER(descricao) LIKE :termo OR LOWER(categoria) LIKE :termo)
                    ORDER BY id DESC
                    LIMIT 1
                """),
                {"uid": int(usuario_id), "termo": f"%{termo_limpo}%"}
            ).fetchone()

        if not registro:
            alvo = f"#{transacao_id}" if transacao_id else f"'{termo_busca}'"
            return {"sucesso": False, "erro": f"Não encontrei o registro {alvo} no seu extrato para exclusão."}

        db.execute(
            text("DELETE FROM transacoes WHERE id = :tid AND usuario_id = :uid"),
            {"tid": registro.id, "uid": int(usuario_id)}
        )
        db.commit()
        return {
            "sucesso": True,
            "id": registro.id,
            "descricao": registro.descricao,
            "valor": float(registro.valor),
            "categoria": registro.categoria,
            "tipo": registro.tipo
        }
    except Exception as e:
        db.rollback()
        return {"sucesso": False, "erro": f"Erro ao apagar registro: {str(e)}"}
    finally:
        db.close()


def _tentar_interceptar_exclusao(usuario_id: int, texto: str) -> dict:
    """
    Intercepta comandos como:
    - 'apague 26', 'apagar #26', 'excluir o gasto em padaria', 'deletar registro 15'
    - 'apagar teto de lazer'
    - 'apagar gasto fixo aluguel', 'excluir renda fixa salário', 'remover despesa fixa 2'
    """
    texto_limpo = (texto or "").strip()
    if not COMANDO_EXCLUSAO_REGEX.match(texto_limpo):
        return None

    # 1. Exclusão de TETO/LIMITE de gastos
    if re.search(r"\b(?:teto|limite|or[cç]amento)\b", texto_limpo, re.IGNORECASE):
        cat_alvo = re.sub(
            r"^(?:apague|apagar|apaga|excluir|exclua|exclui|deletar|delete|deleta|remover|remova|remove)\s+(?:o\s+|a\s+)?(?:teto|limite|or[cç]amento)\s*(?:de\s+|da\s+|do\s+|para\s+)?",
            "",
            texto_limpo,
            flags=re.IGNORECASE
        ).strip()
        cat_inferida = inferir_categoria(cat_alvo) if cat_alvo else "Outros"
        nome_final = cat_inferida if cat_inferida != "Outros" else cat_alvo.capitalize()
        res_teto = excluir_teto_gasto(usuario_id, nome_final)
        novo_resumo = obter_resumo_financeiro(usuario_id)
        if not res_teto or not res_teto.get("sucesso"):
            return {
                "intencao": "excluir_teto",
                "transacao_registrada": False,
                "resumo": novo_resumo,
                "resposta": f"⚠️ Não encontrei nenhum teto de gastos configurado para *{nome_final}*."
            }
        return {
            "intencao": "excluir_teto",
            "transacao_registrada": True,
            "resumo": novo_resumo,
            "resposta": f"🗑️ *Teto de gastos removido:* O limite configurado para *{res_teto.get('categoria') or nome_final}* foi excluído."
        }

    escopo_fixo = _detectar_escopo_fixo(texto_limpo)

    # Limpa verbos e palavras de ligação ("apague o registro 26" -> "26", "apagar gasto fixo aluguel" -> "aluguel")
    corpo = COMANDO_EXCLUSAO_REGEX.sub("", texto_limpo).strip()
    corpo = re.sub(
        r"^(?:o\s+|a\s+|os\s+|as\s+|meu\s+|minha\s+)?(?:gastos?|despesas?|rendas?|receitas?|contas?|item|id|registro|lan[cç]amento|transa[cç][aã]o|n[uú]mero|#)?\s*(?:fix[oa]s?)?\s*(?:em|de|do|da|no|na|com)?\s*#?",
        "",
        corpo,
        flags=re.IGNORECASE
    ).strip()

    match_id = re.match(r"^#?(\d+)\b", corpo)
    tid = int(match_id.group(1)) if match_id else None
    termo = re.sub(r"\d+(?:[.,]\d{1,2})?", "", _limpar_unidades_reais(corpo)).strip() if not match_id else None

    if tid is None and not corpo:
        resumo_atual = obter_resumo_financeiro(usuario_id)
        return {
            "intencao": "excluir_transacao",
            "transacao_registrada": False,
            "resumo": resumo_atual,
            "resposta": "⚠️ Informe o número do ID ou nome do item que deseja apagar (ex: *apague 26*, *apagar gasto em padaria* ou *apagar gasto fixo aluguel*)."
        }

    # 2. Exclusão explícita de Gasto Fixo ou Renda Fixa ("apagar gasto fixo aluguel", "excluir renda fixa 1")
    if escopo_fixo is not None:
        tipo_alvo = escopo_fixo if escopo_fixo in ("gasto", "renda") else None
        res_fixo = excluir_item_fixo_por_termo_ou_id(usuario_id, item_id=tid, termo_busca=termo or corpo, tipo_fixo=tipo_alvo)
        novo_resumo = obter_resumo_financeiro(usuario_id)
        if res_fixo.get("sucesso"):
            return {
                "intencao": f"excluir_{res_fixo['natureza']}",
                "transacao_registrada": True,
                "id": res_fixo["id"],
                "descricao": res_fixo["descricao"],
                "valor": res_fixo["valor"],
                "resumo": novo_resumo,
                "resposta": (
                    f"🗑️ *{res_fixo['rotulo']} #{res_fixo['id']} excluído com sucesso!*\n"
                    f"• *Item removido:* {res_fixo['descricao']} (Dia {res_fixo['dia']})\n"
                    f"• *Valor mensal removido:* R$ {res_fixo['valor']:.2f}\n"
                    f"• *Saldo Disponível Atual:* R$ {novo_resumo['saldo']:.2f}"
                )
            }
        return {
            "intencao": "excluir_fixo",
            "transacao_registrada": False,
            "resumo": novo_resumo,
            "resposta": f"⚠️ {res_fixo['erro']}\nDigite *gastos fixos* ou *rendas fixas* para ver os itens cadastrados."
        }

    # 3. Exclusão de transação variável; se não encontrar por nome, tenta também nos itens fixos
    res = excluir_transacao_por_termo_ou_id(usuario_id, transacao_id=tid, termo_busca=(termo or corpo) if tid is None else None)
    if not res["sucesso"] and tid is None and (termo or corpo):
        res_fixo = excluir_item_fixo_por_termo_ou_id(usuario_id, termo_busca=termo or corpo)
        if res_fixo.get("sucesso"):
            novo_resumo = obter_resumo_financeiro(usuario_id)
            return {
                "intencao": f"excluir_{res_fixo['natureza']}",
                "transacao_registrada": True,
                "id": res_fixo["id"],
                "descricao": res_fixo["descricao"],
                "valor": res_fixo["valor"],
                "resumo": novo_resumo,
                "resposta": (
                    f"🗑️ *{res_fixo['rotulo']} #{res_fixo['id']} excluído com sucesso!*\n"
                    f"• *Item removido:* {res_fixo['descricao']} (Dia {res_fixo['dia']})\n"
                    f"• *Valor mensal removido:* R$ {res_fixo['valor']:.2f}\n"
                    f"• *Saldo Disponível Atual:* R$ {novo_resumo['saldo']:.2f}"
                )
            }

    novo_resumo = obter_resumo_financeiro(usuario_id)
    if res["sucesso"]:
        return {
            "intencao": "excluir_transacao",
            "transacao_registrada": True,
            "resumo": novo_resumo,
            "resposta": (
                f"🗑️ *Registro #{res['id']} excluído com sucesso!*\n"
                f"• *Item removido:* {res['descricao']} ({res['categoria']})\n"
                f"• *Valor estornado:* R$ {res['valor']:.2f}\n"
                f"• *Saldo Disponível Atual:* R$ {novo_resumo['saldo']:.2f}"
            )
        }
    return {
        "intencao": "excluir_transacao",
        "transacao_registrada": False,
        "resumo": novo_resumo,
        "resposta": f"⚠️ {res['erro']}\nDigite *extrato* ou *gastos fixos* para consultar os IDs (#) disponíveis."
    }


def editar_transacao_existente(
    usuario_id: int,
    transacao_id: int = None,
    termo_busca: str = None,
    novo_valor: float = None,
    nova_descricao: str = None,
    nova_categoria: str = None
) -> dict:
    db = SessionLocal()
    try:
        registro = None
        if transacao_id is not None:
            registro = db.execute(
                text("SELECT id, descricao, valor, categoria, tipo FROM transacoes WHERE id = :tid AND usuario_id = :uid LIMIT 1"),
                {"tid": int(transacao_id), "uid": int(usuario_id)}
            ).fetchone()

        if not registro and termo_busca:
            termo_limpo = _limpar_unidades_reais(termo_busca).lower().strip()
            termo_limpo = re.sub(r"\b(?:editar|alterar|atualizar|corrigir|mudar|para|valor|id|item|gasto|de|em)\b", "", termo_limpo).strip()
            if termo_limpo:
                registro = db.execute(
                    text("""
                        SELECT id, descricao, valor, categoria, tipo
                        FROM transacoes
                        WHERE usuario_id = :uid AND (LOWER(descricao) LIKE :termo OR LOWER(categoria) LIKE :termo)
                        ORDER BY id DESC LIMIT 1
                    """),
                    {"uid": int(usuario_id), "termo": f"%{termo_limpo}%"}
                ).fetchone()

        if not registro:
            registro = db.execute(
                text("SELECT id, descricao, valor, categoria, tipo FROM transacoes WHERE usuario_id = :uid ORDER BY id DESC LIMIT 1"),
                {"uid": int(usuario_id)}
            ).fetchone()

        if not registro:
            return {"sucesso": False, "erro": "Não encontrei nenhum lançamento para editar."}

        desc_final = _limpar_unidades_reais(nova_descricao).capitalize() if nova_descricao else registro.descricao
        val_final = float(novo_valor) if (novo_valor is not None and float(novo_valor) > 0) else float(registro.valor)
        cat_final = nova_categoria.capitalize() if nova_categoria else registro.categoria

        db.execute(
            text("UPDATE transacoes SET descricao = :desc, valor = :val, categoria = :cat WHERE id = :tid AND usuario_id = :uid"),
            {"desc": desc_final, "val": val_final, "cat": cat_final, "tid": registro.id, "uid": int(usuario_id)}
        )
        db.commit()
        return {
            "sucesso": True,
            "id": registro.id,
            "descricao_antiga": registro.descricao,
            "valor_antigo": float(registro.valor),
            "descricao": desc_final,
            "valor": val_final,
            "categoria": cat_final,
            "tipo": registro.tipo
        }
    except Exception as e:
        db.rollback()
        return {"sucesso": False, "erro": str(e)}
    finally:
        db.close()


_PALAVRAS_EXTRATO_GERAL = {
    "geral", "completo", "completa", "total", "tudo", "todos", "todas",
    "hoje", "ontem", "mes", "semana", "ano", "atual", "recente", "recentes",
    "bancario", "financeiro", "conta", "meu", "minha", "meus", "minhas",
    "aqui", "pfv", "favor", "agora"
}


def _extrair_termo_consulta_extrato(texto: str):
    """
    Extrai o filtro (categoria ou item) de pedidos de extrato/resumo/consulta,
    aceitando com ou sem preposição:
      - 'extrato alimentacao', 'extrato transporte', 'extrato trasnporte'
      - 'extrato em alimentacao', 'extrato de transporte', 'extrato da padaria'
      - 'meu extrato lazer', 'ver extrato saude', 'resumo transporte'
      - 'quanto gastei em padaria', 'gastos com uber'
    Retorna None quando for pedido de extrato geral ('extrato', 'extrato geral', 'extrato do mês').
    """
    txt = _limpar_unidades_reais(texto or "").strip(" ?!.,;:")
    if not txt:
        return None

    # 1. 'extrato ...' ou 'resumo ...' (preposição OPCIONAL)
    m_ext = re.search(
        r"\b(?:extrato|resumo)\s+(?:(?:em|de|do|da|dos|das|no|na|nos|nas|com|para|por|sobre)\s+)?([a-zA-ZÀ-ÿ0-9,\s'-]+)$",
        txt,
        flags=re.IGNORECASE
    )
    if m_ext:
        termo = m_ext.group(1).strip(" ?!.,;:")
        termo = re.sub(r"^(?:os?\s+|as?\s+|meus?\s+|minhas?\s+|de\s+|do\s+|da\s+|em\s+|no\s+|na\s+)+", "", termo, flags=re.IGNORECASE).strip()
        termo = re.sub(r"\b(?:por\s+favor|pfv|hoje|neste\s+m[eê]s|desse\s+m[eê]s|do\s+m[eê]s|mensal)\b", "", termo, flags=re.IGNORECASE).strip(" ?!.,;:")
        termo_norm = _normalizar(termo)
        palavras = [p for p in re.findall(r"[a-z0-9]+", termo_norm) if p not in _PALAVRAS_EXTRATO_GERAL]
        if palavras:
            return termo
        return None

    # 2. 'quanto gastei ...' ou 'gastos em/de/com ...' (evita colidir com 'gasto pizza' que é lançamento sem valor)
    m_cat = re.search(
        r"(?:quanto\s+(?:eu\s+)?gastei|gastei\s+quanto|gastos)\s+(?:(?:em|de|do|da|dos|das|no|na|nos|nas|com)\s+)?([a-zA-ZÀ-ÿ0-9,\s'-]+)$"
        r"|(?:gasto)\s+(?:em|de|do|da|dos|das|no|na|nos|nas|com)\s+([a-zA-ZÀ-ÿ0-9,\s'-]+)$",
        txt,
        flags=re.IGNORECASE
    )
    if m_cat:
        termo = (m_cat.group(1) or m_cat.group(2) or "").strip(" ?!.,;:")
        termo_norm = _normalizar(termo)
        palavras = [p for p in re.findall(r"[a-z0-9]+", termo_norm) if p not in _PALAVRAS_EXTRATO_GERAL]
        if palavras:
            return termo
    return None


def _consultar_um_termo(usuario_id: int, termo_limpo: str, transacoes: list) -> str:
    termo_norm = _normalizar(termo_limpo)
    despesas = [t for t in transacoes if t.get("tipo") == "despesa"]
    receitas = [t for t in transacoes if t.get("tipo") == "receita"]

    # Consultas genéricas por tipo ('extrato receitas' / 'extrato despesas')
    if termo_norm in ("receita", "receitas", "entrada", "entradas", "ganho", "ganhos"):
        total_rec = sum(float(i.get("valor", 0)) for i in receitas)
        linhas = [
            "💰 *EXTRATO DE RECEITAS*",
            f"• *Total recebido:* R$ {total_rec:.2f}",
            f"• *Lançamentos registrados:* {len(receitas)}"
        ]
        if receitas:
            linhas.append("\n📋 *Entradas registradas:*")
            for item in receitas[:15]:
                linhas.append(f"  • #{item.get('id')} {item.get('descricao')} ({item.get('categoria')}): R$ {float(item.get('valor', 0)):.2f}")
        else:
            linhas.append("\nNenhuma receita registrada até o momento.")
        return "\n".join(linhas)

    if termo_norm in ("despesa", "despesas", "saida", "saidas"):
        total_desp = sum(float(i.get("valor", 0)) for i in despesas)
        linhas = [
            "💸 *EXTRATO DE DESPESAS*",
            f"• *Total gasto:* R$ {total_desp:.2f}",
            f"• *Lançamentos registrados:* {len(despesas)}"
        ]
        if despesas:
            linhas.append("\n📋 *Saídas registradas:*")
            for item in despesas[:15]:
                linhas.append(f"  • #{item.get('id')} {item.get('descricao')} ({item.get('categoria')}): R$ {float(item.get('valor', 0)):.2f}")
        else:
            linhas.append("\nNenhuma despesa registrada até o momento.")
        return "\n".join(linhas)

    # 1. Verifica se bate diretamente (ou por erro de digitação, ex: 'trasnporte' -> 'Transporte') com uma Categoria Oficial
    cat_oficial_alvo = None
    mapa_oficiais_norm = {_normalizar(cat): cat for cat in CATEGORIAS_OFICIAIS}
    if termo_norm in mapa_oficiais_norm:
        cat_oficial_alvo = mapa_oficiais_norm[termo_norm]
    elif len(termo_norm) >= 4:
        for cat_norm, cat_orig in mapa_oficiais_norm.items():
            if cat_norm.startswith(termo_norm):
                cat_oficial_alvo = cat_orig
                break
        if not cat_oficial_alvo:
            aprox = difflib.get_close_matches(termo_norm, mapa_oficiais_norm.keys(), n=1, cutoff=0.80)
            if aprox:
                cat_oficial_alvo = mapa_oficiais_norm[aprox[0]]

    # 2. Filtra por item específico (ex: "padaria", "uber", "gasolina")
    itens_por_descricao = [
        t for t in transacoes
        if termo_norm and (termo_norm in _normalizar(t.get("descricao", "")) or _normalizar(t.get("descricao", "")) in termo_norm)
    ]

    # Se o usuário perguntou por um item específico (ex: "padaria") e há lançamentos com esse nome
    if itens_por_descricao and not cat_oficial_alvo:
        total_item = sum(float(i.get("valor", 0)) for i in itens_por_descricao)
        linhas = [
            f"🔎 *CONSULTA POR ITEM/LOCAL: {termo_limpo.upper()}*",
            f"• *Total em '{termo_limpo.capitalize()}':* R$ {total_item:.2f}",
            f"• *Quantidade de lançamentos:* {len(itens_por_descricao)}\n",
            "📋 *Detalhamento:*"
        ]
        for item in itens_por_descricao[:15]:
            linhas.append(f"  • #{item.get('id')} {item.get('descricao')} ({item.get('categoria')}): R$ {float(item.get('valor', 0)):.2f}")
        alerta_teto = verificar_alerta_teto_categoria(usuario_id, termo_limpo)
        if alerta_teto:
            linhas.append(f"\n{alerta_teto}")
        return "\n".join(linhas)

    # 3. Se não achou direto como categoria oficial, tenta inferir pelo mapa (despesa ou receita)
    if not cat_oficial_alvo:
        cat_inferida = inferir_categoria(termo_limpo, "despesa")
        if cat_inferida != "Outros":
            cat_oficial_alvo = cat_inferida
        else:
            cat_rec = inferir_categoria(termo_limpo, "receita")
            if _tem_palavra_receita(termo_limpo) or cat_rec == "Salário":
                cat_oficial_alvo = cat_rec

    if cat_oficial_alvo:
        eh_cat_receita = cat_oficial_alvo in CATEGORIAS_RECEITA
        base_itens = receitas if eh_cat_receita else despesas
        itens_cat = [t for t in base_itens if _normalizar(t.get("categoria", "")) == _normalizar(cat_oficial_alvo)]
        total_cat = sum(float(i.get("valor", 0)) for i in itens_cat)
        rotulo_total = "Total recebido na categoria" if eh_cat_receita else "Total gasto na categoria"
        linhas = [
            f"📂 *EXTRATO DA CATEGORIA: {cat_oficial_alvo.upper()}*",
            f"• *{rotulo_total}:* R$ {total_cat:.2f}",
            f"• *Lançamentos registrados:* {len(itens_cat)}"
        ]
        if not eh_cat_receita:
            alerta_teto = verificar_alerta_teto_categoria(usuario_id, cat_oficial_alvo)
            if alerta_teto:
                linhas.append(alerta_teto)

        if itens_cat:
            linhas.append("\n📋 *Itens lançados nesta categoria:*")
            for item in itens_cat[:15]:
                linhas.append(f"  • #{item.get('id')} {item.get('descricao')}: R$ {float(item.get('valor', 0)):.2f}")
        else:
            linhas.append("\nNenhum lançamento registrado nesta categoria até o momento.")
        return "\n".join(linhas)

    # Caso não exista nem como item nem como categoria do mapa, retorna a lista de categorias oficiais
    lista_str = ", ".join(CATEGORIAS_OFICIAIS)
    return (
        f"🤔 Não encontrei registros para *'{termo_limpo}'*.\n\n"
        f"📌 *Categorias oficiais disponíveis:*\n{lista_str}\n\n"
        f"💡 Experimente perguntar: *'extrato Alimentação'*, *'extrato Transporte'* ou *'quanto gastei em padaria'*."
    )


def gerar_consulta_categoria_ou_item(usuario_id: int, termo_busca: str) -> str:
    """
    Intenção 5 ('consultar_categoria'): Busca quanto o usuário gastou/recebeu em uma ou mais categorias oficiais
    (ex: 'extrato Alimentação', 'extrato Transporte', 'extrato alimentação e transporte') OU em um item/local específico.
    """
    termo_limpo = _limpar_unidades_reais(termo_busca or "").strip()
    termo_limpo = re.sub(
        r"^(?:ver\s+|mostrar\s+|mostra\s+|manda\s+|me\s+manda\s+)?(?:o\s+|meu\s+)?(?:quanto\s+eu\s+gastei|quanto\s+gastei|extrato|resumo|gastos?)\s*(?:em|de|do|da|dos|das|no|na|nos|nas|com|sobre)?\s*",
        "",
        termo_limpo,
        flags=re.IGNORECASE
    ).strip(" ?!.,;:")

    transacoes = listar_transacoes(usuario_id, limite=200)

    # Suporte a múltiplas categorias/itens em uma mesma mensagem (ex: "extrato alimentacao e transporte")
    partes = [p.strip(" ?!.,;:") for p in re.split(r"\s*,\s*|\s+e\s+", termo_limpo, flags=re.IGNORECASE) if p.strip(" ?!.,;:")]
    if len(partes) > 1:
        blocos = [_consultar_um_termo(usuario_id, parte, transacoes) for parte in partes]
        return "\n\n".join(blocos)

    return _consultar_um_termo(usuario_id, termo_limpo, transacoes)


def analisar_viabilidade_gasto(usuario_id: int, valor_compra: float, categoria: str, descricao: str) -> str:
    """
    Intenção 1 ('aconselhamento'): Responde se o usuário pode comprar algo (NÃO registra transação),
    cruzando saldo atual, gastos fixos e Teto de Gastos da categoria.
    """
    resumo = obter_resumo_financeiro(usuario_id)
    saldo_atual = float(resumo.get("saldo", 0.0))
    total_entradas = float(resumo.get("total_receitas", 0.0))
    novo_saldo = saldo_atual - float(valor_compra)

    if total_entradas <= 0 and saldo_atual <= 0:
        return (
            "⚠️ *Aconselhamento Financeiro (RN01):* Você ainda não possui rendas ou saldo positivo cadastrado. "
            "Cadastre seu salário ou receita antes de realizar novos gastos."
        )

    tetos = listar_tetos_gastos(usuario_id)
    aviso_teto = ""
    estoura_teto = False
    for t in tetos:
        if _normalizar(t["categoria"]) in (_normalizar(categoria), _normalizar(descricao)):
            projecao_cat = t["gasto_atual"] + float(valor_compra)
            if projecao_cat > t["valor_teto"]:
                estoura_teto = True
                aviso_teto = (
                    f"\n🚨 *Atenção ao Teto de {t['categoria']}:* Seu limite é R$ {t['valor_teto']:.2f} "
                    f"e com esta compra você atingirá *R$ {projecao_cat:.2f}* (ultrapassando o teto!)."
                )
            else:
                aviso_teto = (
                    f"\n🎯 *Dentro do Teto de {t['categoria']}:* Após a compra, seu consumo ficará em "
                    f"R$ {projecao_cat:.2f} de R$ {t['valor_teto']:.2f}."
                )

    if novo_saldo < 0:
        return (
            f"🛑 *Compra Não Recomendada ({descricao} - R$ {valor_compra:.2f}):*\n"
            f"• Seu saldo disponível atual é de *R$ {saldo_atual:.2f}*.\n"
            f"• Essa despesa deixaria sua conta no negativo em *R$ {novo_saldo:.2f}*.{aviso_teto}\n"
            f"*(Nenhuma transação foi registrada)*"
        )

    if estoura_teto or novo_saldo < (saldo_atual * 0.2):
        return (
            f"⚠️ *Cautela Recomendada ({descricao} - R$ {valor_compra:.2f}):*\n"
            f"• Você tem saldo suficiente (sobrariam *R$ {novo_saldo:.2f}*), mas a compra compromete sua reserva ou teto.{aviso_teto}\n"
            f"*(Nenhuma transação foi registrada)*"
        )

    return (
        f"✅ *Compra Viável ({descricao} - R$ {valor_compra:.2f})!*\n"
        f"• *Saldo Atual:* R$ {saldo_atual:.2f}\n"
        f"• *Saldo Projetado após a compra:* R$ {novo_saldo:.2f}{aviso_teto}\n"
        f"*(Simulação concluída — nenhuma transação foi registrada)*"
    )


def verificar_alerta_teto_categoria(usuario_id: int, categoria_ou_item: str) -> str:
    tetos = listar_tetos_gastos(usuario_id)
    alvo_norm = _normalizar(categoria_ou_item)
    for t in tetos:
        if _normalizar(t["categoria"]) == alvo_norm:
            if t["estourou"]:
                excesso = t["gasto_atual"] - t["valor_teto"]
                return (
                    f"🚨 *ALERTA DE TETO EXCEDIDO ({t['categoria']}):* "
                    f"Gasto acumulado de *R$ {t['gasto_atual']:.2f}* ({t['percentual']:.0f}%) para um teto de *R$ {t['valor_teto']:.2f}* "
                    f"(excedeu R$ {excesso:.2f})!"
                )
            elif t["percentual"] >= 80:
                return (
                    f"⚠️ *Alerta de Teto ({t['categoria']}):* Você já atingiu *{t['percentual']:.0f}%* do limite "
                    f"(R$ {t['gasto_atual']:.2f} / R$ {t['valor_teto']:.2f}). Restam R$ {t['disponivel']:.2f}."
                )
            else:
                return (
                    f"🎯 *Teto {t['categoria']}:* R$ {t['gasto_atual']:.2f} / R$ {t['valor_teto']:.2f} ({t['percentual']:.0f}% usado)."
                )
    return ""


def _extrair_categoria_teto_texto(texto: str):
    """
    Extrai a categoria/item quando o usuário consulta um teto específico
    (ex: 'teto alimentação', 'qual meu teto de lazer?', 'ver limite de transporte').
    Retorna None se o usuário pediu todos os tetos ('meus tetos', 'ver tetos').
    """
    limpo = re.sub(
        r"\b(?:qual|quais|como|esta|estao|ver|mostrar|mostra|consultar|consulte|meu|meus|minha|minhas|"
        r"o|os|a|as|de|da|do|dos|das|para|em|no|na|teto|tetos|limite|limites|orcamento|orçamento|"
        r"gasto|gastos|mensal|mensais)\b|[?!.]",
        " ",
        texto or "",
        flags=re.IGNORECASE
    )
    limpo = re.sub(r"\s+", " ", limpo).strip()
    if not limpo:
        return None
    cat = inferir_categoria(limpo, "despesa")
    return cat if cat != "Outros" else limpo.capitalize()


def gerar_relatorio_tetos_texto(usuario_id: int, categoria_filtro: str = None) -> str:
    tetos = listar_tetos_gastos(usuario_id)
    alvo_cat = None
    if categoria_filtro:
        cf_norm = _normalizar(categoria_filtro)
        if cf_norm not in ("", "todos", "tudo", "geral", "teto", "tetos", "limite", "limites", "outros"):
            cat_inf = inferir_categoria(categoria_filtro, "despesa")
            alvo_cat = cat_inf if cat_inf != "Outros" else categoria_filtro.strip().capitalize()

    if not tetos:
        if alvo_cat:
            return (
                f"🎯 *TETO DE GASTOS: {alvo_cat.upper()}*\n"
                f"Você ainda não configurou um teto de gastos para *{alvo_cat}*.\n\n"
                f"💡 Para definir agora, envie: `definir teto de {alvo_cat} para 500`"
            )
        return (
            "🎯 *TETOS DE GASTOS (ORÇAMENTO MENSAL)*\n"
            "Nenhum teto de gastos configurado até o momento.\n\n"
            "💡 *Exemplos para criar pelo chat:*\n"
            "• `definir teto de Alimentação para 600`\n"
            "• `teto Lazer 300`"
        )

    if alvo_cat:
        alvo_norm = _normalizar(alvo_cat)
        filtrados = [
            t for t in tetos
            if _normalizar(t.get("categoria", "")) == alvo_norm
            or alvo_norm in _normalizar(t.get("categoria", ""))
        ]
        if not filtrados:
            existentes = ", ".join(t["categoria"] for t in tetos)
            return (
                f"🎯 *TETO DE GASTOS: {alvo_cat.upper()}*\n"
                f"Nenhum teto configurado para *{alvo_cat}*.\n"
                f"• *Tetos ativos no momento:* {existentes}\n\n"
                f"💡 Para criar, envie: `teto {alvo_cat} 500`"
            )
        t = filtrados[0]
        icone = "🔴" if t["estourou"] else ("🟡" if t["percentual"] >= 80 else "🟢")
        status = "🚨 *Teto Excedido!*" if t["estourou"] else ("⚠️ *Atenção (>= 80%)*" if t["percentual"] >= 80 else "✅ *Dentro do Orçamento*")
        return (
            f"🎯 *TETO DE GASTOS: {t['categoria'].upper()}*\n"
            f"{icone} *Status:* {status}\n"
            f"• *Gasto Acumulado:* R$ {t['gasto_atual']:.2f} ({t['percentual']:.0f}%)\n"
            f"• *Limite Mensal:* R$ {t['valor_teto']:.2f}\n"
            f"• *Saldo Disponível no Teto:* R$ {t['disponivel']:.2f}"
        )

    linhas = ["🎯 *ACOMPANHAMENTO DOS TETOS DE GASTOS*"]
    for t in tetos:
        icone = "🔴" if t["estourou"] else ("🟡" if t["percentual"] >= 80 else "🟢")
        linhas.append(
            f"{icone} *{t['categoria']}*: R$ {t['gasto_atual']:.2f} de R$ {t['valor_teto']:.2f} "
            f"({t['percentual']:.0f}%) — Disponível: R$ {t['disponivel']:.2f}"
        )
    return "\n".join(linhas)


def gerar_extrato_agrupado(usuario_id: int) -> str:
    resumo = obter_resumo_financeiro(usuario_id)
    transacoes = listar_transacoes(usuario_id, limite=50)
    gastos_fixos = listar_gastos_fixos(usuario_id)
    tetos_map = {_normalizar(t["categoria"]): t for t in resumo.get("tetos_gastos", [])}

    linhas = [
        "📊 *EXTRATO FINANCEIRO AGRUPADO*",
        f"• *Total de Entradas:* R$ {resumo['total_receitas']:.2f}",
        f"• *Total de Saídas:* R$ {resumo['total_despesas']:.2f}",
        f"• *Saldo Disponível Atual:* R$ {resumo['saldo']:.2f}\n"
    ]

    fixos_ativos = [g for g in gastos_fixos if g.get("ativo", g.get("is_active", True))]
    if fixos_ativos:
        linhas.append("📌 *Gastos Fixos Mensais:*")
        for g in fixos_ativos:
            desc = g.get("descricao") or g.get("description") or "Gasto Fixo"
            val = float(g.get("valor") or g.get("amount") or 0.0)
            dia = g.get("dia_vencimento") or g.get("due_day") or 10
            linhas.append(f"  - {desc} (Dia {dia}): R$ {val:.2f}")
        linhas.append("")

    por_categoria = defaultdict(list)
    for t in transacoes:
        if t.get("tipo") == "despesa":
            por_categoria[t.get("categoria") or "Outros"].append(t)

    if por_categoria:
        linhas.append("🗂️ *Gastos Variáveis por Categoria:*")
        for cat, itens in por_categoria.items():
            subtotal = sum(float(i.get("valor", 0)) for i in itens)
            info_teto = ""
            if _normalizar(cat) in tetos_map:
                t_obj = tetos_map[_normalizar(cat)]
                info_teto = f" | 🎯 Teto: R$ {t_obj['valor_teto']:.2f} ({t_obj['percentual']:.0f}%)"
            linhas.append(f"▸ *{cat}* (Subtotal: R$ {subtotal:.2f}{info_teto}):")
            for item in itens[:10]:
                linhas.append(f"   • #{item.get('id')} {item.get('descricao')}: R$ {float(item.get('valor', 0)):.2f}")

    linhas.append("\n💡 *Dica:* Para excluir um item, digite `apague ID` (ex: `apague 26`).")
    return "\n".join(linhas)


def gerar_grafico_financeiro_png(usuario_id: int) -> io.BytesIO:
    resumo = obter_resumo_financeiro(usuario_id)
    entradas = float(resumo.get("total_receitas", 0.0))
    saidas = float(resumo.get("total_despesas", 0.0))
    categorias = resumo.get("despesas_por_categoria", [])
    evolucao = resumo.get("grafico_evolucao", {"labels": ["Hoje"], "saldos": [resumo.get("saldo", 0.0)]})

    fig, axes = plt.subplots(1, 3, figsize=(15, 4.5), facecolor="#0f172a")
    for ax in axes:
        ax.set_facecolor("#1e293b")
        ax.tick_params(colors="#f8fafc", labelsize=8)
        for spine in ax.spines.values():
            spine.set_color("#334155")

    axes[0].bar(["Entradas", "Saídas"], [entradas, saidas], color=["#10b981", "#ef4444"], width=0.45)
    axes[0].set_title("Entradas vs. Saídas (R$)", color="#f8fafc", fontweight="bold", fontsize=10)

    if categorias:
        axes[1].pie(
            [float(c["total"]) for c in categorias],
            labels=[c["categoria"] for c in categorias],
            autopct="%1.1f%%",
            textprops={"color": "#f8fafc", "fontsize": 8},
            startangle=140
        )
    else:
        axes[1].text(0.5, 0.5, "Sem despesas", color="#94a3b8", ha="center", va="center")
    axes[1].set_title("Gastos por Categoria", color="#f8fafc", fontweight="bold", fontsize=10)

    ev_labels = evolucao.get("labels") or ["Hoje"]
    ev_saldos = evolucao.get("saldos") or [resumo.get("saldo", 0.0)]
    axes[2].plot(ev_labels, ev_saldos, color="#3b82f6", marker="o", linewidth=2)
    axes[2].fill_between(range(len(ev_saldos)), ev_saldos, color="#3b82f6", alpha=0.18)
    axes[2].set_title("Evolução do Saldo (R$)", color="#f8fafc", fontweight="bold", fontsize=10)
    axes[2].tick_params(axis="x", rotation=25)

    plt.tight_layout()
    buf = io.BytesIO()
    plt.savefig(buf, format="png", dpi=120, facecolor=fig.get_facecolor())
    plt.close(fig)
    buf.seek(0)
    return buf


def enviar_grafico_telegram(chat_id: str, usuario_id: int, legenda: str = "📊 Seus Relatórios Gráficos Financeiros") -> bool:
    if not TELEGRAM_BOT_TOKEN or not chat_id:
        return False
    try:
        buf = gerar_grafico_financeiro_png(usuario_id)
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto"
        files = {"photo": ("relatorio_financeiro.png", buf.getvalue(), "image/png")}
        data = {"chat_id": str(chat_id), "caption": legenda}
        resp = requests.post(url, data=data, files=files, timeout=15)
        return resp.status_code == 200
    except Exception:
        return False


# ==================== MEMÓRIA DE CONTEXTO PENDENTE (COMPLETAR EM 2 TURNOS) ====================

def _salvar_contexto_pendente(
    usuario_id: int,
    intencao: str,
    descricao: str = None,
    categoria: str = None,
    valor: float = None,
    dia_mes: int = None,
    sim_viabilidade: bool = False,
    faltando: str = "valor"
):
    _CONTEXTO_PENDENTE_USUARIO[int(usuario_id)] = {
        "intencao": intencao,
        "descricao": descricao,
        "categoria": categoria,
        "valor": float(valor) if (valor is not None and float(valor) > 0) else None,
        "dia_mes": dia_mes,
        "sim_viabilidade": bool(sim_viabilidade),
        "faltando": faltando,  # 'valor' (ex: "gasto pizza") ou 'descricao' (ex: "gasto 10")
        "timestamp": time.time()
    }


def _obter_contexto_pendente(usuario_id: int, historico: list = None):
    uid = int(usuario_id)
    ctx = _CONTEXTO_PENDENTE_USUARIO.get(uid)
    if ctx:
        if (time.time() - ctx.get("timestamp", 0)) <= _TTL_CONTEXTO_PENDENTE:
            return ctx
        _CONTEXTO_PENDENTE_USUARIO.pop(uid, None)

    # Fallback stateless: reconstrói a partir da última pergunta do assistente no histórico do banco
    if historico:
        for m in reversed(historico[-4:]):
            rem = str(m.get("remetente", "")).lower()
            if rem not in ("user", "usuario", "usuário"):
                msg_bot = m.get("mensagem") or ""
                # Caso 1: faltava o valor ("Qual é o valor de *Pizza*?" ou "Qual é o valor do gasto fixo *Internet* (Moradia, dia 5)?")
                m_item = re.search(r"Qual\s+(?:é\s+)?o\s+valor\s+(?:do\s+gasto\s+fixo\s+|da\s+renda\s+fixa\s+|de\s+)\*([^*]+)\*", msg_bot, re.IGNORECASE)
                if m_item:
                    desc = m_item.group(1).strip()
                    eh_gasto_fixo = "do gasto fixo" in msg_bot.lower()
                    eh_renda_fixa = "da renda fixa" in msg_bot.lower()
                    eh_rec = eh_renda_fixa or ("registrar como receita" in msg_bot.lower())
                    eh_sim = "analisar a viabilidade" in msg_bot.lower()
                    m_dia = re.search(r"dia\s+(\d{1,2})", msg_bot, re.IGNORECASE)
                    dia_rec = int(m_dia.group(1)) if m_dia else None
                    tipo = "receita" if eh_rec else "despesa"
                    if eh_sim:
                        int_rec = "aconselhamento"
                    elif eh_gasto_fixo:
                        int_rec = "cadastrar_gasto_fixo"
                    elif eh_renda_fixa:
                        int_rec = "cadastrar_renda_fixa"
                    else:
                        int_rec = "registrar_receita" if eh_rec else "registrar_despesa"
                    return {
                        "intencao": int_rec,
                        "descricao": desc,
                        "categoria": inferir_categoria(desc, tipo),
                        "valor": None,
                        "dia_mes": dia_rec,
                        "sim_viabilidade": eh_sim,
                        "faltando": "valor",
                        "timestamp": time.time()
                    }
                # Caso 2: faltava onde/com o que gastou ("Onde ou com o que você gastou *R$ 10.00*?")
                m_val = re.search(r"(?:gastou|recebeu)\s+\*R\$\s*(\d+(?:[.,]\d{1,2})?)\*", msg_bot, re.IGNORECASE)
                if m_val:
                    val_rec = float(m_val.group(1).replace(",", "."))
                    eh_rec = "recebeu" in msg_bot.lower() or "origem dessa receita" in msg_bot.lower()
                    return {
                        "intencao": "registrar_receita" if eh_rec else "registrar_despesa",
                        "descricao": None,
                        "categoria": None,
                        "valor": val_rec,
                        "dia_mes": None,
                        "sim_viabilidade": False,
                        "faltando": "descricao",
                        "timestamp": time.time()
                    }
                break
    return None


def _limpar_contexto_pendente(usuario_id: int):
    _CONTEXTO_PENDENTE_USUARIO.pop(int(usuario_id), None)


def _eh_resposta_apenas_valor(texto: str, valor_extraido) -> bool:
    """Detecta se o usuário respondeu apenas o valor (ex: '50', '50 reais', 'R$ 45,90', 'trinta reais', 'é 50')."""
    if valor_extraido is None or float(valor_extraido) <= 0:
        return False
    desc_residual = limpar_descricao(texto, "despesa")
    return not desc_residual


def _eh_comando_autonomo(texto: str) -> bool:
    """Verifica se o texto é um comando novo independente (ex: 'saldo', 'meus tetos', 'apague 10', 'editar...')."""
    n = _normalizar(texto)
    if COMANDO_EXCLUSAO_REGEX.match(texto.strip()) or pediu_grafico(texto):
        return True
    if re.match(r"^(?:editar|edite|alterar|altere|atualizar|corrigir|mudar|saldo|extrato|resumo|meus\s+tetos|teto|gastos?\s+fixos?|rendas?\s+fixas?)\b", n):
        return True
    return False


def _tentar_resolver_contexto_pendente(usuario_id: int, texto: str, resumo: dict, historico: list = None):
    n = _normalizar(texto)
    if n in ("cancelar", "cancela", "deixa", "esquece", "nao", "não"):
        if _obter_contexto_pendente(usuario_id, historico):
            _limpar_contexto_pendente(usuario_id)
            return {
                "intencao": "conversa_geral",
                "transacao_registrada": False,
                "resumo": resumo,
                "resposta": "✅ Operação pendente cancelada. Como posso ajudar?"
            }

    ctx = _obter_contexto_pendente(usuario_id, historico)
    if not ctx:
        return None

    faltando = ctx.get("faltando", "valor")
    valor_msg = extrair_valor_monetario(texto)

    # MODO B: Faltava ONDE/DESCRIÇÃO (ex: usuário mandou "gasto 10" -> bot perguntou onde -> usuário respondeu "padaria")
    if faltando == "descricao":
        if _eh_comando_autonomo(texto) or (valor_msg is not None and float(valor_msg) > 0):
            # Usuário enviou outro comando completo com número ou consulta: limpa pendência e segue fluxo normal
            _limpar_contexto_pendente(usuario_id)
            return None

        intencao_alvo = ctx.get("intencao") or "registrar_despesa"
        tipo_alvo = "receita" if "receita" in intencao_alvo or "renda" in intencao_alvo else "despesa"
        desc_informada = limpar_descricao(texto, tipo=tipo_alvo)
        if not desc_informada:
            _limpar_contexto_pendente(usuario_id)
            return None

        _limpar_contexto_pendente(usuario_id)
        val_alvo = float(ctx.get("valor") or 0.0)
        cat_alvo = inferir_categoria(f"{desc_informada} {texto}", tipo_alvo)
        return _executar_acao_estruturada(
            usuario_id,
            f"{desc_informada} {val_alvo}",
            {
                "intencao": intencao_alvo,
                "valor": val_alvo,
                "categoria": cat_alvo,
                "descricao": desc_informada,
                "dia_mes": ctx.get("dia_mes")
            },
            resumo,
            ignorar_travas_texto=True
        )

    # MODO A: Faltava o VALOR (ex: usuário mandou "gasto pizza" ou "dá pra comprar pizza" -> respondeu "50")
    if not _eh_resposta_apenas_valor(texto, valor_msg):
        # O usuário mandou um novo comando completo: descarta a pendência anterior e segue o fluxo normal
        _limpar_contexto_pendente(usuario_id)
        return None

    _limpar_contexto_pendente(usuario_id)
    intencao_alvo = ctx.get("intencao") or "registrar_despesa"
    desc_alvo = ctx.get("descricao") or "Lançamento"
    cat_alvo = ctx.get("categoria") or inferir_categoria(desc_alvo, "receita" if "receita" in intencao_alvo or "renda" in intencao_alvo else "despesa")

    return _executar_acao_estruturada(
        usuario_id,
        f"{desc_alvo} {valor_msg}",
        {
            "intencao": intencao_alvo,
            "valor": float(valor_msg),
            "categoria": cat_alvo,
            "descricao": desc_alvo,
            "dia_mes": ctx.get("dia_mes")
        },
        resumo,
        ignorar_travas_texto=True
    )


# ==================== INTERPRETAÇÃO CENTRAL (AS 12 INTENÇÕES) ====================

def interpretar_mensagem_financeira(usuario_id: int, mensagem_usuario: str) -> dict:
    if isinstance(usuario_id, str) and isinstance(mensagem_usuario, int):
        usuario_id, mensagem_usuario = mensagem_usuario, usuario_id

    texto = (mensagem_usuario or "").strip()

    # RF07: Bloqueio de Moeda Estrangeira
    if MOEDAS_ESTRANGEIRAS_REGEX.search(texto):
        return {
            "intencao": "erro_moeda",
            "transacao_registrada": False,
            "resposta": (
                "⚠️ *Operação Negada (RF07):* O sistema utiliza exclusivamente o Real Brasileiro (BRL - R$). "
                "Valores em moedas estrangeiras não são aceitos."
            )
        }

    # PRIORIDADE 1: Comando de Exclusão ("apague 26", "excluir #26", "apagar padaria", "apagar gasto fixo aluguel")
    exclusao = _tentar_interceptar_exclusao(usuario_id, texto)
    if exclusao is not None:
        _limpar_contexto_pendente(usuario_id)
        return exclusao

    resumo = obter_resumo_financeiro(usuario_id)
    historico_recente = listar_historico_mensagens(usuario_id, limite=8)

    # PRIORIDADE 2: Se havia um item aguardando apenas o valor (ex: "dá pra comprar pizza" -> "50"), conclui e cadastra!
    resolvido = _tentar_resolver_contexto_pendente(usuario_id, texto, resumo, historico_recente)
    if resolvido is not None:
        return resolvido

    ultimas_transacoes = listar_transacoes(usuario_id, limite=6)

    client = obter_cliente_groq()
    if client:
        resultado_llm = _processar_com_llm(client, usuario_id, texto, resumo, historico_recente, ultimas_transacoes)
        if resultado_llm is not None:
            return resultado_llm

    return _motor_nlu_inteligente_local(usuario_id, texto, resumo)


def _processar_com_llm(client, usuario_id: int, texto: str, resumo: dict, historico: list, ultimas_transacoes: list) -> dict:
    tetos_str = ", ".join(
        [f"{t['categoria']}: R$ {t['gasto_atual']:.2f}/R$ {t['valor_teto']:.2f}" for t in resumo.get("tetos_gastos", [])]
    ) or "Nenhum teto configurado"

    ultimas_str = "\n".join(
        [f"- ID #{t.get('id')}: {t['tipo'].upper()} R$ {t['valor']:.2f} ({t['categoria']} - {t['descricao']})" for t in ultimas_transacoes]
    ) or "Sem transações recentes."

    prompt_sistema = f"""Você é o Assistente Financeiro Inteligente do sistema FinanceControl.
=== CONTEXTO ATUAL DO USUÁRIO (BRL - R$) ===
• Saldo Disponível: R$ {resumo['saldo']:.2f} | Entradas: R$ {resumo['total_receitas']:.2f} | Saídas: R$ {resumo['total_despesas']:.2f}
• Tetos de Gastos Ativos: {tetos_str}
• Últimas Transações:
{ultimas_str}

=== REGRAS DE CLASSIFICAÇÃO DAS 12 INTENÇÕES ===
1. "aconselhamento": QUALQUER pergunta de viabilidade, mesmo com valor e item (ex: "posso comprar um relógio de 50 reais?", "dá pra pedir um lanche de 70 hoje?", "consigo pagar 300 no tênis?", "vale a pena gastar 200 num show?"). Frases com "?", "dá pra", "posso", "consigo", "vale a pena", "será que" NUNCA são registrar_despesa. NÃO registre transação.
2. "registrar_despesa" | "registrar_receita": Gastos ou ganhos variáveis/avulsos JÁ ocorridos (ex: "gastei 50 reais na padaria", "lanche 50", "recebi 300 de freela", "paguei 89,90 na mensalidade da academia").
   POLARIDADE (atenção ao sujeito do verbo):
   - RECEITA (dinheiro ENTRANDO): "me pagaram", "pagaram-me", "me pagou", "me mandaram um pix", "recebi", "ganhei", "entrou", "caiu o pix", "vendi".
   - DESPESA (dinheiro SAINDO): "paguei", "gastei", "comprei", "pedi", "mandei um pix pro...", "torrei", "almocei".
   - "Me pagaram 75 que estavam devendo" = registrar_receita (NÃO é despesa).
3. "cadastrar_gasto_fixo" | "cadastrar_renda_fixa": SOMENTE comandos explícitos de cadastro recorrente (ex: "cadastra minha despesa fixa de internet 100 todo dia 15", "todo mês pago 1500 de aluguel", "aluguel todo dia 10 de 1500", "salário dia 5 4000 reais"). Preencha "dia_mes".
   - A palavra "mensalidade" sozinha NÃO torna o gasto fixo: "Paguei 89,90 na mensalidade da academia" = registrar_despesa (pagamento avulso no passado).
4. "editar_transacao": Quando o usuário pedir para editar, alterar, atualizar ou corrigir um lançamento variável OU um gasto/renda fixa (ex: "editar padaria para 35 reais", "alterar lanche para 40", "editar id 12 para 100", "editar gasto fixo aluguel para 1600", "alterar renda fixa salário para 4500"). Coloque em "termo_busca" o item a ser buscado (ex: "Padaria", "Aluguel", "Salário"), em "transacao_id" o ID numérico se informado, em "valor" o novo valor float, em "dia_mes" o novo dia se informado, e em "nova_descricao" se quiser renomear.
5. "consultar_categoria": Perguntas ou pedidos de extrato/resumo de uma ou mais categorias ou itens específicos, COM ou SEM preposição (ex: "extrato alimentação", "extrato transporte", "extrato alimentação e transporte", "extrato em gasolina", "quanto gastei em padaria", "quanto gastei com uber"). Coloque em "termo_busca" o item ou categoria exata que o usuário pediu (ex: "Alimentação", "Transporte", "padaria").
6. "consultar_saldo": Pedidos de saldo geral, extrato geral ou resumo completo (SEM especificar categoria ou item, ex: "extrato", "saldo", "extrato geral").
7. "enviar_grafico": SOMENTE pedidos explícitos de gráfico/relatório visual (ex: "me manda o gráfico", "gráfico de pizza", "mostrar gráficos", "evolução do saldo"). A palavra "pizza"/"pizzaria" sozinha é COMIDA: "Gastei 60 reais na pizzaria" = registrar_despesa (Alimentação).
8. "ambiguidade": Quando informou apenas verbo e valor sem dizer onde/o quê (ex: "gastei 50", "paguei 100") ou quando informou o item mas faltou o valor (ex: "comprei um tênis", "dá pra comprar pizza?"). Se o item foi informado sem valor, preencha "descricao" com o item (ex: "Tênis", "Pizza") para que o sistema pergunte o valor e cadastre na resposta seguinte.
9. "excluir_transacao": Quando o usuário pedir para apagar, deletar, excluir ou remover uma transação OU gasto/renda fixa (ex: "apague 26", "apagar o gasto em padaria", "apagar gasto fixo aluguel", "excluir renda fixa salário"). Coloque em "transacao_id" o número do ID ou em "termo_busca" o nome do item. JAMAIS classifique "apague" como registrar_despesa!
10. "definir_teto": Quando pedir para definir, criar ou configurar um teto de gastos / limite / orçamento para uma categoria ou item (ex: "definir teto de alimentação para 600", "teto lazer 300"). Coloque a categoria/item em "categoria" (ou "termo_busca") e o limite em "valor".
11. "consultar_teto": Quando perguntar sobre seus tetos ou limites de gastos, gerais ou de uma categoria específica (ex: "como estão meus tetos?", "teto alimentação", "qual meu teto de lazer?"). Se especificou uma categoria, coloque-a em "termo_busca" (ex: "Alimentação"); se pediu todos, deixe "termo_busca" como null.
12. "excluir_teto": Quando pedir para remover/apagar um teto de gastos (ex: "remover teto de lazer").
13. "consultar_fixos": Quando o usuário pedir para ver/listar seus gastos fixos e/ou rendas fixas (ex: "gasto fixo", "meus gastos fixos", "renda fixa", "minhas rendas fixas", "gastos e rendas fixas"). Coloque em "termo_busca": "gasto" (só gastos fixos), "renda" (só rendas fixas) ou "ambos".

=== REGRAS DE VALOR ===
• "valor" é float em BRL com 2 casas: "89,90" -> 89.9; "1.500,00" -> 1500.0.
• Converta números por extenso: "trinta reais" -> 30.0; "vinte e cinco" -> 25.0; "cento e vinte" -> 120.0; "quinhentos" -> 500.0; "vinte reais e cinquenta centavos" -> 20.5.
• Gírias monetárias equivalem a reais: "50 conto", "80 pila", "30 mango" -> 50.0, 80.0, 30.0.
• "um"/"uma" antes de substantivo é artigo, NÃO é valor ("um lanche de 35" -> 35.0).

=== REGRAS DA DESCRIÇÃO (OBRIGATÓRIO) ===
• "descricao" é um rótulo CURTO (1 a 4 palavras), substantivo, com a 1ª letra maiúscula, ortografia corrigida e marcas com grafia oficial.
• REMOVA: verbos ("foi", "almocei", "mandei", "paguei", "deu"), artigos iniciais ("um", "uma"), valores, gírias de moeda ("conto", "pila", "mango", "reais"), advérbios de tempo ("hoje", "hj", "ontem", "à noite"), companhia ("com a galera"), pronomes e "?".
• Exemplos: "Foi 50 conto de gasolina no posto" -> "Gasolina no posto" | "Comprei uma camiseta de 80 pila" -> "Camiseta" | "Recebi 200 conto de bônus do trabalho" -> "Bônus do trabalho" | "Almocei no resturante e deu 28" -> "Restaurante" | "Mandei um pix de 150 pro dentista" -> "Dentista" | "Cinema hj com a galera 40" -> "Cinema" | "Um lanche no ifood 35" -> "Lanche iFood" | "Mercado hoje 200" -> "Mercado" | "Mc donalds 32" -> "McDonald's" | "Me pagaram 75 que estavam devendo" -> "Dívida recebida".

=== REGRAS DE CATEGORIA ===
• Reconheça marcas e redes: McDonald's, Burger King, Subway, KFC, Habib's, iFood, Rappi, pizzaria, lanchonete -> "Alimentação"; Uber, 99, posto -> "Transporte"; Netflix, Spotify, cinema -> "Lazer".
• Tolere erros de digitação comuns ("resturante" = restaurante -> "Alimentação"; "farmacia" -> "Saúde").
• "Salário" APENAS para remuneração fixa do emprego (salário, holerite, adiantamento salarial, 13º, férias, bolsa de estágio).
• "Renda Extra" para entradas esporádicas: pix recebido, "me pagaram", dívida recebida, aula particular, comissão, freela, bônus, venda, gorjeta, reembolso.
• Despesas NUNCA usam "Salário"/"Renda Extra"; receitas NUNCA usam categorias de despesa.

Responda APENAS com um objeto JSON válido:
{{
  "intencao": "aconselhamento" | "registrar_despesa" | "registrar_receita" | "cadastrar_gasto_fixo" | "cadastrar_renda_fixa" | "consultar_fixos" | "editar_transacao" | "consultar_categoria" | "consultar_saldo" | "enviar_grafico" | "ambiguidade" | "excluir_transacao" | "definir_teto" | "consultar_teto" | "excluir_teto" | "conversa_geral",
  "valor": numero_float_ou_null,
  "dia_mes": numero_int_ou_null,
  "categoria": "Alimentação" | "Transporte" | "Moradia" | "Vestuário" | "Saúde" | "Educação" | "Lazer" | "Salário" | "Renda Extra" | "Outros",
  "descricao": "rótulo curto e capitalizado conforme as REGRAS DA DESCRIÇÃO",
  "termo_busca": "item/categoria para busca, edição ou exclusão ou null",
  "transacao_id": numero_int_ou_null,
  "nova_descricao": "novo nome se edição ou null",
  "nova_categoria": "nova categoria se edição ou null",
  "resposta_usuario": "resposta amigável em português"
}}"""

    mensagens_llm = [{"role": "system", "content": prompt_sistema}]
    for m in historico[-4:]:
        # O histórico é salvo com remetente "usuario" (não "user"): antes TODAS as falas do usuário
        # eram enviadas ao LLM como se fossem do assistente.
        role = "user" if str(m.get("remetente", "")).lower() in ("user", "usuario", "usuário") else "assistant"
        mensagens_llm.append({"role": role, "content": m.get("mensagem", "")})
    mensagens_llm.append({"role": "user", "content": texto})

    try:
        completion = client.chat.completions.create(
            model=MODELO_GROQ,
            messages=mensagens_llm,
            temperature=0.0,
            response_format={"type": "json_object"}
        )
        dados = json.loads(completion.choices[0].message.content)
    except Exception as e:
        # Antes a falha era silenciosa e o motor local (com os bugs do CSV) assumia sem aviso.
        print(f"⚠️ [IA/Groq] Falha na chamada ao LLM ({type(e).__name__}: {e}). Usando motor local.")
        return None
    try:
        return _executar_acao_estruturada(usuario_id, texto, dados, resumo)
    except Exception as e:
        print(f"⚠️ [IA] Erro ao executar ação do LLM ({type(e).__name__}: {e}). Usando motor local.")
        return None


def _executar_acao_estruturada(usuario_id: int, texto_original: str, dados: dict, resumo_antes: dict, ignorar_travas_texto: bool = False) -> dict:
    intencao = dados.get("intencao", "conversa_geral")
    valor_bruto = dados.get("valor")
    valor_extraido = extrair_valor_monetario(texto_original)
    valor = _arredondar_brl(valor_bruto) if (valor_bruto is not None and _arredondar_brl(valor_bruto)) else valor_extraido
    # Se a frase tem número explícito com decimal ou extenso e o LLM truncou/errou, prioriza o extrator determinístico
    if not ignorar_travas_texto and valor_extraido is not None and (valor is None or abs(float(valor) - float(valor_extraido)) >= 0.01):
        valor = valor_extraido

    dia_mes = dados.get("dia_mes") or extrair_dia_do_mes(texto_original)
    descricao_bruta = (dados.get("descricao") or "").strip()
    resposta_ia = dados.get("resposta_usuario", "")

    # Trava de segurança: qualquer comando iniciado por "apague/excluir/deletar" vai para exclusão
    if not ignorar_travas_texto and (COMANDO_EXCLUSAO_REGEX.match(texto_original.strip()) or COMANDO_EXCLUSAO_REGEX.match(descricao_bruta)):
        interceptado = _tentar_interceptar_exclusao(usuario_id, texto_original)
        if interceptado:
            return interceptado

    # ==================== TRAVAS DETERMINÍSTICAS PÓS-LLM (CORREÇÃO DOS 6 BUGS) ====================
    if not ignorar_travas_texto:
        # [FIX #2] Pergunta de viabilidade ou frase interrogativa NUNCA pode ser persistida como transação
        if eh_pergunta_viabilidade(texto_original) or (
            eh_mensagem_interrogativa(texto_original)
            and intencao in ("registrar_despesa", "registrar_receita", "cadastrar_gasto_fixo", "cadastrar_renda_fixa")
        ):
            intencao = "aconselhamento"

        # [FIX #4] Se o LLM classificou como enviar_grafico apenas por "pizza"/"pizzaria", corrige para despesa
        if intencao == "enviar_grafico" and not pediu_grafico(texto_original):
            if valor and valor > 0:
                polaridade_txt = detectar_polaridade(texto_original)
                intencao = "registrar_receita" if polaridade_txt == "receita" else "registrar_despesa"

        # [FIX #6] Pagamento avulso no passado ("Paguei 89,90 na mensalidade da academia") NÃO é cadastro fixo
        if intencao in ("cadastrar_gasto_fixo", "cadastrar_renda_fixa") and not eh_cadastro_recorrente(texto_original):
            intencao = "registrar_receita" if intencao == "cadastrar_renda_fixa" else "registrar_despesa"

        # [FIX #3] Correção determinística de polaridade ("Me pagaram 75 que estavam devendo" -> receita)
        polaridade_detectada = detectar_polaridade(texto_original)
        if intencao in ("registrar_despesa", "registrar_receita"):
            if polaridade_detectada == "receita":
                intencao = "registrar_receita"
            elif polaridade_detectada == "despesa":
                intencao = "registrar_despesa"
            elif _tem_palavra_receita(texto_original):
                intencao = "registrar_receita"

        # Se pediu "extrato <categoria/item>" (ex: "extrato alimentação", "extrato transporte") e o LLM classificou como consultar_saldo, redireciona para consultar_categoria
        if intencao == "consultar_saldo":
            termo_ext = _extrair_termo_consulta_extrato(texto_original)
            if termo_ext:
                intencao = "consultar_categoria"
                dados = {**dados, "termo_busca": termo_ext}

        # Se pediu para REGISTRAR gasto/renda fixa sem valor (ex: "registrar gasto fixo internet todo dia 5") e o LLM classificou como consultar_fixos, redireciona para cadastro (2 turnos)
        if intencao == "consultar_fixos":
            escopo_f = _detectar_escopo_fixo(texto_original)
            if escopo_f is not None and not valor:
                eh_renda_f = escopo_f == "renda" or any(r in _normalizar(texto_original) for r in ("salario", "renda", "recebo", "bolsa", "aposentadoria"))
                desc_f = limpar_descricao(texto_original, tipo="receita" if eh_renda_f else "despesa")
                tem_verbo_cad = bool(re.search(r"\b(?:registrar|registre|cadastrar|cadastre|cadastra|adicionar|adicione|adiciona|lancar|lance|criar|crie|todo\s+dia|todo\s+mes)\b", _normalizar(texto_original)))
                if desc_f and (tem_verbo_cad or dia_mes is not None):
                    intencao = "cadastrar_renda_fixa" if eh_renda_f else "cadastrar_gasto_fixo"

    tipo_fluxo = "receita" if intencao in ("registrar_receita", "cadastrar_renda_fixa") else "despesa"

    # [FIX #1] Limpeza semântica da descrição (tanto do retorno do LLM quanto do texto original)
    desc_limpa_llm = limpar_descricao(descricao_bruta, tipo=tipo_fluxo, contexto=texto_original) if descricao_bruta else ""
    desc_limpa_txt = limpar_descricao(texto_original, tipo=tipo_fluxo, contexto=texto_original)
    # Se o LLM devolveu frase longa/suja ou vazia, usa a limpeza sobre o texto original
    if not desc_limpa_llm or len(desc_limpa_llm.split()) > 5:
        descricao = desc_limpa_txt or desc_limpa_llm
    else:
        descricao = desc_limpa_llm

    # [FIX #6] Categorização ajustada por tipo, marcas, erros de digitação e Salário vs. Renda Extra
    categoria = _ajustar_categoria(dados.get("categoria"), texto_original, descricao, tipo_fluxo)

    # 1. ACONSELHAMENTO FINANCEIRO (NÃO registra transação; se faltar valor mas tiver item, pergunta o valor e salva pendência)
    if intencao == "aconselhamento":
        val_simulado = float(valor) if (valor and float(valor) > 0) else (extrair_valor_monetario(texto_original) or 0.0)
        if val_simulado <= 0:
            if descricao:
                _salvar_contexto_pendente(
                    usuario_id,
                    intencao="aconselhamento",
                    descricao=descricao,
                    categoria=categoria,
                    sim_viabilidade=True
                )
                return {
                    "intencao": "aguardando_valor",
                    "transacao_registrada": False,
                    "categoria": categoria,
                    "descricao": descricao,
                    "resumo": resumo_antes,
                    "resposta": (
                        f"🤔 Qual é o valor de *{descricao}* ({categoria})?\n"
                        f"Digite apenas o valor em Reais (ex: `50`) para eu analisar a viabilidade para você."
                    )
                }
            return {
                "intencao": "ambiguidade",
                "transacao_registrada": False,
                "resumo": resumo_antes,
                "resposta": "🤔 Para eu analisar se a compra vale a pena, informe o item e o valor em Reais (ex: *'posso comprar um relógio de 150 reais?'*)."
            }
        desc_simulada = descricao or "Compra"
        analise = analisar_viabilidade_gasto(usuario_id, val_simulado, categoria, desc_simulada)
        return {
            "intencao": "aconselhamento",
            "transacao_registrada": False,
            "valor": val_simulado,
            "categoria": categoria,
            "descricao": desc_simulada,
            "resumo": resumo_antes,
            "resposta": analise
        }

    # Se o usuário enviou uma intenção de registro com item claro mas SEM valor (ex: "comprei uma pizza", "registrar gasto fixo internet todo dia 5")
    if intencao in ("registrar_despesa", "registrar_receita", "cadastrar_gasto_fixo", "cadastrar_renda_fixa") and (not valor or float(valor) <= 0) and descricao:
        _salvar_contexto_pendente(
            usuario_id,
            intencao=intencao,
            descricao=descricao,
            categoria=categoria,
            dia_mes=dia_mes,
            sim_viabilidade=False
        )
        info_dia = f", dia {int(dia_mes)}" if (dia_mes and 1 <= int(dia_mes) <= 31) else ""
        if intencao == "cadastrar_gasto_fixo":
            pergunta_val = f"🤔 Qual é o valor do gasto fixo *{descricao}* ({categoria}{info_dia})?\nDigite apenas o valor em Reais (ex: `100`) para eu cadastrar imediatamente."
        elif intencao == "cadastrar_renda_fixa":
            pergunta_val = f"🤔 Qual é o valor da renda fixa *{descricao}* ({categoria}{info_dia})?\nDigite apenas o valor em Reais (ex: `3500`) para eu cadastrar imediatamente."
        else:
            acao_txt = "registrar como receita" if "receita" in intencao else "cadastrar"
            pergunta_val = f"🤔 Qual é o valor de *{descricao}* ({categoria})?\nDigite apenas o valor em Reais (ex: `50`) para eu {acao_txt} imediatamente."
        return {
            "intencao": "aguardando_valor",
            "transacao_registrada": False,
            "categoria": categoria,
            "descricao": descricao,
            "dia_mes": dia_mes,
            "resumo": resumo_antes,
            "resposta": pergunta_val
        }

    # 2. REGISTRAR DESPESA OU RECEITA VARIÁVEL
    elif intencao in ("registrar_despesa", "registrar_receita") and valor and float(valor) > 0:
        # Se após limpar não sobrou nenhuma descrição semântica (ex: "gastei 50", "gasto 10"), pergunta onde foi e salva pendência
        if not descricao:
            eh_rec = intencao == "registrar_receita"
            _salvar_contexto_pendente(
                usuario_id,
                intencao=intencao,
                valor=float(valor),
                dia_mes=dia_mes,
                faltando="descricao"
            )
            pergunta = (
                f"🤔 De onde você recebeu *R$ {float(valor):.2f}*?\n"
                f"Digite apenas a descrição/origem dessa receita (ex: `Freela`, `Comissão`) para eu cadastrar."
                if eh_rec else
                f"🤔 Onde ou com o que você gastou *R$ {float(valor):.2f}*?\n"
                f"Digite apenas o local ou item (ex: `Padaria`, `Uber`, `Lanche`) para eu cadastrar."
            )
            return {
                "intencao": "aguardando_descricao",
                "transacao_registrada": False,
                "valor": float(valor),
                "resumo": resumo_antes,
                "resposta": pergunta
            }
        tipo_banco = "despesa" if intencao == "registrar_despesa" else "receita"
        descricao_limpa = descricao

        if not _ja_registrado_recentemente(usuario_id, tipo_banco, float(valor), descricao_limpa):
            res_db = registrar_transacao(
                usuario_id=usuario_id,
                tipo=tipo_banco,
                valor=float(valor),
                categoria=categoria,
                descricao=descricao_limpa,
                moeda="BRL"
            )
            if not res_db.get("sucesso"):
                return {"intencao": "erro", "transacao_registrada": False, "resposta": res_db.get("erro", "Erro ao registrar.")}
        else:
            res_db = {"sucesso": True}

        novo_resumo = obter_resumo_financeiro(usuario_id)
        icone = "💸" if tipo_banco == "despesa" else "💰"
        msg = (
            f"✅ *{tipo_banco.capitalize()} registrada com sucesso!*\n"
            f"• *Descrição:* {descricao_limpa}\n"
            f"• *Categoria:* {categoria}\n"
            f"• *Valor:* {icone} R$ {float(valor):.2f}\n"
            f"• *Saldo Disponível Atual:* R$ {novo_resumo['saldo']:.2f}"
        )
        if res_db.get("alerta"):
            msg += f"\n\n{res_db['alerta']}"
        if tipo_banco == "despesa":
            alerta_teto = verificar_alerta_teto_categoria(usuario_id, categoria) or verificar_alerta_teto_categoria(usuario_id, descricao_limpa)
            if alerta_teto:
                msg += f"\n\n{alerta_teto}"

        return {
            "intencao": intencao,
            "transacao_registrada": True,
            "tipo": tipo_banco,
            "valor": float(valor),
            "categoria": categoria,
            "descricao": descricao_limpa,
            "resumo": novo_resumo,
            "resposta": msg
        }

    # 3. CADASTRAR GASTO FIXO OU RENDA FIXA RECORRENTE
    elif intencao == "cadastrar_renda_fixa" and valor and float(valor) > 0:
        dia_pag = int(dia_mes) if (dia_mes and 1 <= int(dia_mes) <= 31) else 5
        desc_fixa = descricao or "Salário"
        criar_renda_fixa(usuario_id, desc_fixa, float(valor), dia_pag, True)
        novo_resumo = obter_resumo_financeiro(usuario_id)
        return {
            "intencao": "cadastrar_renda_fixa",
            "transacao_registrada": True,
            "valor": float(valor),
            "categoria": categoria,
            "descricao": desc_fixa,
            "resumo": novo_resumo,
            "resposta": (
                f"✅ *Renda Fixa Mensal Cadastrada!*\n"
                f"• *Descrição:* {desc_fixa}\n"
                f"• *Valor:* 💰 R$ {float(valor):.2f} (Todo dia {dia_pag})\n"
                f"• *Saldo Disponível Atual:* R$ {novo_resumo['saldo']:.2f}"
            )
        }

    elif intencao == "cadastrar_gasto_fixo" and valor and float(valor) > 0:
        dia_venc = int(dia_mes) if (dia_mes and 1 <= int(dia_mes) <= 31) else 10
        desc_fixa = descricao or "Gasto Fixo"
        criar_gasto_fixo(usuario_id, desc_fixa, float(valor), dia_venc, True, categoria=categoria)
        novo_resumo = obter_resumo_financeiro(usuario_id)
        return {
            "intencao": "cadastrar_gasto_fixo",
            "transacao_registrada": True,
            "valor": float(valor),
            "categoria": categoria,
            "descricao": desc_fixa,
            "resumo": novo_resumo,
            "resposta": (
                f"📌 *Gasto Fixo Mensal Cadastrado!*\n"
                f"• *Descrição:* {desc_fixa}\n"
                f"• *Valor:* 💸 R$ {float(valor):.2f} (Vencimento dia {dia_venc})\n"
                f"• *Saldo Disponível Atual:* R$ {novo_resumo['saldo']:.2f}"
            )
        }

    # 4. EDITAR TRANSAÇÃO VARIÁVEL OU GASTO/RENDA FIXA (VALOR, DIA OU DESCRIÇÃO)
    elif intencao in ("editar_transacao", "editar_fixo", "editar_gasto_fixo", "editar_renda_fixa"):
        escopo_fixo = _detectar_escopo_fixo(texto_original)
        if intencao == "editar_gasto_fixo":
            escopo_fixo = "gasto"
        elif intencao == "editar_renda_fixa":
            escopo_fixo = "renda"

        tid = dados.get("transacao_id")
        termo_edicao = dados.get("termo_busca") or descricao
        val_novo = float(valor) if (valor and float(valor) > 0) else None
        dia_novo = int(dia_mes) if (dia_mes and 1 <= int(dia_mes) <= 31) else None
        nova_desc = dados.get("nova_descricao")
        if not nova_desc:
            m_para = re.search(r"\bpara\s+([a-zA-ZÀ-ÿ][a-zA-ZÀ-ÿ0-9\s'-]*)$", _limpar_unidades_reais(texto_original).strip(" .!?"), re.IGNORECASE)
            if m_para and extrair_valor_monetario(m_para.group(1)) is None and extrair_dia_do_mes(m_para.group(1)) is None:
                nova_desc = m_para.group(1).strip()

        def _formatar_msg_edicao_fixo(res_f, saldo_atual):
            mudou_desc = res_f["descricao_antiga"].lower() != res_f["descricao"].lower()
            mudou_val = abs(res_f["valor_antigo"] - res_f["valor"]) >= 0.01
            linha_desc = (
                f"• *Descrição Anterior:* {res_f['descricao_antiga']} ➡️ *Nova Descrição:* {res_f['descricao']} (Dia {res_f['dia']})\n"
                if mudou_desc else f"• *Descrição:* {res_f['descricao']} (Dia {res_f['dia']})\n"
            )
            linha_val = (
                f"• *Valor Anterior:* R$ {res_f['valor_antigo']:.2f} ➡️ *Novo Valor:* R$ {res_f['valor']:.2f}\n"
                if mudou_val else f"• *Valor Mensal:* R$ {res_f['valor']:.2f}\n"
            )
            return (
                f"✏️ *{res_f['rotulo']} #{res_f['id']} editado com sucesso!*\n"
                f"{linha_desc}{linha_val}"
                f"• *Saldo Disponível Atual:* R$ {saldo_atual:.2f}"
            )

        if escopo_fixo is not None:
            tipo_alvo = escopo_fixo if escopo_fixo in ("gasto", "renda") else None
            res_fixo = editar_item_fixo_existente(
                usuario_id=usuario_id,
                item_id=tid,
                termo_busca=termo_edicao,
                novo_valor=val_novo,
                novo_dia=dia_novo,
                nova_descricao=nova_desc,
                tipo_fixo=tipo_alvo
            )
            novo_resumo = obter_resumo_financeiro(usuario_id)
            if res_fixo.get("sucesso"):
                return {
                    "intencao": f"editar_{res_fixo['natureza']}",
                    "transacao_registrada": True,
                    "id": res_fixo["id"],
                    "descricao_antiga": res_fixo["descricao_antiga"],
                    "descricao": res_fixo["descricao"],
                    "valor": res_fixo["valor"],
                    "dia_mes": res_fixo["dia"],
                    "resumo": novo_resumo,
                    "resposta": _formatar_msg_edicao_fixo(res_fixo, novo_resumo["saldo"])
                }
            return {
                "intencao": "erro",
                "transacao_registrada": False,
                "resumo": resumo_antes,
                "resposta": f"⚠️ {res_fixo['erro']}\nExemplo: *'editar gasto fixo aluguel para 1600'* ou *'editar descrição do gasto fixo aluguel para Moradia'*."
            }

        # Se não falou "fixo", mas o termo bate exatamente com um gasto/renda fixa e não há ID de transação
        if tid is None and termo_edicao:
            gastos_f = listar_gastos_fixos(usuario_id)
            rendas_f = listar_rendas_fixas(usuario_id)
            if _buscar_item_fixo(gastos_f, termo_busca=termo_edicao) or _buscar_item_fixo(rendas_f, termo_busca=termo_edicao):
                res_fixo = editar_item_fixo_existente(
                    usuario_id=usuario_id,
                    termo_busca=termo_edicao,
                    novo_valor=val_novo,
                    novo_dia=dia_novo,
                    nova_descricao=nova_desc
                )
                if res_fixo.get("sucesso"):
                    novo_resumo = obter_resumo_financeiro(usuario_id)
                    return {
                        "intencao": f"editar_{res_fixo['natureza']}",
                        "transacao_registrada": True,
                        "id": res_fixo["id"],
                        "descricao_antiga": res_fixo["descricao_antiga"],
                        "descricao": res_fixo["descricao"],
                        "valor": res_fixo["valor"],
                        "dia_mes": res_fixo["dia"],
                        "resumo": novo_resumo,
                        "resposta": _formatar_msg_edicao_fixo(res_fixo, novo_resumo["saldo"])
                    }

        res_edicao = editar_transacao_existente(
            usuario_id=usuario_id,
            transacao_id=tid,
            termo_busca=termo_edicao,
            novo_valor=val_novo,
            nova_descricao=nova_desc,
            nova_categoria=dados.get("nova_categoria")
        )
        if not res_edicao["sucesso"]:
            return {
                "intencao": "erro",
                "transacao_registrada": False,
                "resumo": resumo_antes,
                "resposta": f"⚠️ {res_edicao['erro']}\nExemplo: *'editar padaria para 35 reais'* ou *'editar gasto fixo aluguel para 1600'*."
            }
        novo_resumo = obter_resumo_financeiro(usuario_id)
        return {
            "intencao": "editar_transacao",
            "transacao_registrada": True,
            "resumo": novo_resumo,
            "resposta": (
                f"✏️ *Registro #{res_edicao['id']} editado com sucesso!*\n"
                f"• *Descrição:* {res_edicao['descricao']} ({res_edicao['categoria']})\n"
                f"• *Valor Anterior:* R$ {res_edicao['valor_antigo']:.2f} ➡️ *Novo Valor:* R$ {res_edicao['valor']:.2f}\n"
                f"• *Saldo Disponível Atual:* R$ {novo_resumo['saldo']:.2f}"
            )
        }

    # 4B. CONSULTAR GASTOS FIXOS E/OU RENDAS FIXAS
    elif intencao == "consultar_fixos":
        escopo_txt = _detectar_escopo_fixo(texto_original)
        escopo = escopo_txt or dados.get("termo_busca") or "ambos"
        if _normalizar(escopo) not in ("gasto", "gastos", "despesa", "despesas", "renda", "rendas", "receita", "receitas", "ambos"):
            escopo = "ambos"
        return {
            "intencao": "consultar_fixos",
            "transacao_registrada": False,
            "filtro": escopo,
            "resumo": resumo_antes,
            "resposta": gerar_relatorio_fixos_texto(usuario_id, filtro=escopo)
        }

    # 5. CONSULTAR CATEGORIA OU ITEM ESPECÍFICO ("quanto gastei em padaria", "extrato em alimentacao")
    elif intencao == "consultar_categoria":
        termo = dados.get("termo_busca") or dados.get("categoria") or texto_original
        relatorio_cat = gerar_consulta_categoria_ou_item(usuario_id, termo)
        return {
            "intencao": "consultar_categoria",
            "transacao_registrada": False,
            "resumo": resumo_antes,
            "resposta": relatorio_cat
        }

    # 6. CONSULTAR SALDO / EXTRATO GERAL AGRUPADO
    elif intencao == "consultar_saldo":
        return {
            "intencao": "consultar_saldo",
            "transacao_registrada": False,
            "resumo": resumo_antes,
            "resposta": gerar_extrato_agrupado(usuario_id)
        }

    # 7. ENVIAR GRÁFICO (WEB + TELEGRAM)
    elif intencao == "enviar_grafico":
        novo_resumo = obter_resumo_financeiro(usuario_id)
        return {
            "intencao": "enviar_grafico",
            "enviar_grafico": True,
            "exibir_graficos_web": True,
            "transacao_registrada": False,
            "resumo": novo_resumo,
            "graficos": {
                "pizza": novo_resumo["grafico_pizza"],
                "colunas": novo_resumo["grafico_colunas"],
                "evolucao": novo_resumo["grafico_evolucao"]
            },
            "resposta": (
                "📈 *Aqui está o resumo visual das suas finanças!*\n"
                "Foram gerados os 3 relatórios: **Pizza (Gastos por Categoria)**, **Barras (Entradas vs. Saídas)** e **Linha (Evolução do Saldo)**."
            )
        }

    # 8. AMBIGUIDADE (Se tiver descrição mas faltar valor -> pergunta o valor; se tiver valor mas faltar descrição -> pergunta onde foi)
    elif intencao == "ambiguidade":
        pol = detectar_polaridade(texto_original)
        eh_rec = pol == "receita" or (pol is None and _tem_palavra_receita(texto_original))
        int_pendente = "registrar_receita" if eh_rec else "registrar_despesa"

        if descricao and (not valor or float(valor) <= 0):
            cat_pendente = inferir_categoria(f"{descricao} {texto_original}", "receita" if eh_rec else "despesa")
            eh_sim = eh_pergunta_viabilidade(texto_original) or eh_mensagem_interrogativa(texto_original)
            int_salva = "aconselhamento" if eh_sim else int_pendente
            _salvar_contexto_pendente(
                usuario_id,
                intencao=int_salva,
                descricao=descricao,
                categoria=cat_pendente,
                dia_mes=dia_mes,
                sim_viabilidade=eh_sim,
                faltando="valor"
            )
            acao_txt = "registrar como receita" if eh_rec else ("analisar a viabilidade para você" if eh_sim else "cadastrar")
            return {
                "intencao": "aguardando_valor",
                "transacao_registrada": False,
                "categoria": cat_pendente,
                "descricao": descricao,
                "resumo": resumo_antes,
                "resposta": (
                    f"🤔 Qual é o valor de *{descricao}* ({cat_pendente})?\n"
                    f"Digite apenas o valor em Reais (ex: `50`) para eu {acao_txt}."
                )
            }

        if valor and float(valor) > 0 and not descricao:
            _salvar_contexto_pendente(
                usuario_id,
                intencao=int_pendente,
                valor=float(valor),
                dia_mes=dia_mes,
                faltando="descricao"
            )
            pergunta = (
                f"🤔 De onde você recebeu *R$ {float(valor):.2f}*?\n"
                f"Digite apenas a descrição/origem dessa receita (ex: `Freela`, `Comissão`) para eu cadastrar."
                if eh_rec else
                f"🤔 Onde ou com o que você gastou *R$ {float(valor):.2f}*?\n"
                f"Digite apenas o local ou item (ex: `Padaria`, `Uber`, `Lanche`) para eu cadastrar."
            )
            return {
                "intencao": "aguardando_descricao",
                "transacao_registrada": False,
                "valor": float(valor),
                "resumo": resumo_antes,
                "resposta": pergunta
            }

        return {
            "intencao": "ambiguidade",
            "transacao_registrada": False,
            "resumo": resumo_antes,
            "resposta": resposta_ia or (
                "🤔 *Preciso de mais um detalhe (RF06):* Você informou o valor, mas não especificou onde ou com o que foi o gasto.\n"
                "Por favor, envie novamente completo (ex: *'Gastei 50 na padaria'* ou *'Lanche 50'*)."
            )
        }

    # 9. EXCLUIR TRANSAÇÃO OU ITEM FIXO ("apague 26", "apagar o gasto em padaria", "apagar gasto fixo aluguel")
    elif intencao == "excluir_transacao":
        interceptado = _tentar_interceptar_exclusao(usuario_id, texto_original)
        if interceptado:
            return interceptado
        tid = dados.get("transacao_id")
        termo = dados.get("termo_busca") or descricao
        escopo_fixo = _detectar_escopo_fixo(texto_original)
        if escopo_fixo is not None:
            res_fixo = excluir_item_fixo_por_termo_ou_id(
                usuario_id, item_id=tid, termo_busca=termo, tipo_fixo=escopo_fixo if escopo_fixo in ("gasto", "renda") else None
            )
            novo_resumo = obter_resumo_financeiro(usuario_id)
            if res_fixo.get("sucesso"):
                return {
                    "intencao": f"excluir_{res_fixo['natureza']}",
                    "transacao_registrada": True,
                    "id": res_fixo["id"],
                    "descricao": res_fixo["descricao"],
                    "valor": res_fixo["valor"],
                    "resumo": novo_resumo,
                    "resposta": (
                        f"🗑️ *{res_fixo['rotulo']} #{res_fixo['id']} excluído com sucesso!*\n"
                        f"• *Item removido:* {res_fixo['descricao']} (Dia {res_fixo['dia']})\n"
                        f"• *Valor mensal removido:* R$ {res_fixo['valor']:.2f}\n"
                        f"• *Saldo Disponível Atual:* R$ {novo_resumo['saldo']:.2f}"
                    )
                }
        res_del = excluir_transacao_por_termo_ou_id(usuario_id, transacao_id=tid, termo_busca=termo)
        novo_resumo = obter_resumo_financeiro(usuario_id)
        if res_del["sucesso"]:
            return {
                "intencao": "excluir_transacao",
                "transacao_registrada": True,
                "resumo": novo_resumo,
                "resposta": (
                    f"🗑️ *Registro #{res_del['id']} excluído com sucesso!*\n"
                    f"• *Item removido:* {res_del['descricao']} ({res_del['categoria']})\n"
                    f"• *Valor estornado:* R$ {res_del['valor']:.2f}\n"
                    f"• *Saldo Disponível Atual:* R$ {novo_resumo['saldo']:.2f}"
                )
            }
        return {
            "intencao": "excluir_transacao",
            "transacao_registrada": False,
            "resumo": novo_resumo,
            "resposta": f"⚠️ {res_del['erro']}"
        }

    # 10. DEFINIR TETO DE GASTOS
    elif intencao == "definir_teto" and valor and float(valor) > 0:
        alvo_teto = dados.get("termo_busca") or categoria
        if _normalizar(alvo_teto) in ("outros", "teto", "limite", ""):
            alvo_teto = inferir_categoria(texto_original)
        res_teto = salvar_teto_gasto(usuario_id, alvo_teto, float(valor))
        novo_resumo = obter_resumo_financeiro(usuario_id)
        alerta = verificar_alerta_teto_categoria(usuario_id, alvo_teto)
        return {
            "intencao": "definir_teto",
            "transacao_registrada": True,
            "resumo": novo_resumo,
            "resposta": (
                f"🎯 *Teto de Gastos Definido!*\n"
                f"• *Categoria / Item:* {res_teto.get('categoria', alvo_teto)}\n"
                f"• *Orçamento Máximo:* R$ {float(valor):.2f}\n"
                f"{alerta}"
            )
        }

    # 11. CONSULTAR TETOS DE GASTOS (Geral ou filtrado por categoria: ex "teto alimentação")
    elif intencao == "consultar_teto":
        cat_filtro = dados.get("termo_busca") or _extrair_categoria_teto_texto(texto_original)
        return {
            "intencao": "consultar_teto",
            "transacao_registrada": False,
            "categoria": cat_filtro,
            "resumo": resumo_antes,
            "resposta": gerar_relatorio_tetos_texto(usuario_id, categoria_filtro=cat_filtro)
        }

    # 12. EXCLUIR TETO DE GASTOS
    elif intencao == "excluir_teto":
        alvo = dados.get("termo_busca") or categoria
        res_teto = excluir_teto_gasto(usuario_id, alvo)
        novo_resumo = obter_resumo_financeiro(usuario_id)
        if not res_teto or not res_teto.get("sucesso"):
            return {
                "intencao": "excluir_teto",
                "transacao_registrada": False,
                "resumo": novo_resumo,
                "resposta": f"⚠️ Não encontrei nenhum teto de gastos configurado para *{alvo}*."
            }
        return {
            "intencao": "excluir_teto",
            "transacao_registrada": True,
            "resumo": novo_resumo,
            "resposta": f"🗑️ O teto de gastos para *{res_teto.get('categoria') or alvo}* foi removido com sucesso."
        }

    return {
        "intencao": intencao,
        "transacao_registrada": False,
        "resumo": resumo_antes,
        "resposta": resposta_ia or gerar_extrato_agrupado(usuario_id)
    }


# ==================== FALLBACK DETERMINÍSTICO LOCAL (AS 12 INTENÇÕES OFFLINE) ====================

def _motor_nlu_inteligente_local(usuario_id: int, texto: str, resumo: dict) -> dict:
    # 9. Exclusão prioritária ("apague 26", "excluir padaria", "apagar gasto fixo aluguel")
    exclusao = _tentar_interceptar_exclusao(usuario_id, texto)
    if exclusao is not None:
        return exclusao

    texto_limpo = _limpar_unidades_reais(texto)
    texto_lower = texto_limpo.lower().strip()
    valor = extrair_valor_monetario(texto)
    dia_mes = extrair_dia_do_mes(texto)

    # 10, 11, 12. Teto de Gastos ("definir teto alimentação 600", "meus tetos", "teto alimentação")
    if any(k in texto_lower for k in ["teto", "limite de gasto", "orcamento", "orçamento"]):
        if valor and valor > 0:
            cat = inferir_categoria(texto_limpo, "despesa")
            if cat == "Outros":
                palavras = [
                    p for p in re.findall(r"[a-zA-ZÀ-ÿ]+", texto_limpo)
                    if p.lower() not in ("definir", "criar", "teto", "limite", "orcamento", "orçamento", "de", "da", "do", "para", "em", "gasto", "gastos")
                ]
                cat = " ".join(palavras).capitalize() if palavras else "Outros"
            return _executar_acao_estruturada(usuario_id, texto, {
                "intencao": "definir_teto",
                "categoria": cat,
                "termo_busca": cat,
                "valor": valor
            }, resumo)
        cat_consulta = _extrair_categoria_teto_texto(texto)
        return _executar_acao_estruturada(usuario_id, texto, {
            "intencao": "consultar_teto",
            "termo_busca": cat_consulta
        }, resumo)

    # 7. [FIX #4] Enviar Gráfico SOMENTE quando solicitado explicitamente ("pizza"/"pizzaria" NÃO disparam gráfico)
    if pediu_grafico(texto):
        return _executar_acao_estruturada(usuario_id, texto, {"intencao": "enviar_grafico"}, resumo)

    # 4. Editar Transação ou Gasto/Renda Fixa ("editar padaria para 35", "editar gasto fixo aluguel para 1600", "editar descrição do gasto fixo aluguel para Moradia")
    if re.match(r"^(?:editar|edite|alterar|altere|atualizar|atualize|corrigir|corrija|mudar|mude|renomear|renomeie)\b", texto_lower):
        match_id = re.search(r"\b(?:id|item|registro|#)\s*(\d+)\b", texto_lower)
        tid = int(match_id.group(1)) if match_id else None

        # Se a parte após "para" não contém valor numérico nem dia, trata como nova descrição (renomeação)
        nova_desc_local = None
        m_para = re.search(r"\bpara\s+([a-zA-ZÀ-ÿ][a-zA-ZÀ-ÿ0-9\s'-]*)$", texto_limpo.strip(" .!?"), re.IGNORECASE)
        if m_para and extrair_valor_monetario(m_para.group(1)) is None and extrair_dia_do_mes(m_para.group(1)) is None:
            nova_desc_local = m_para.group(1).strip()

        termo_edicao = re.sub(
            r"^(?:editar|edite|alterar|altere|atualizar|atualize|corrigir|corrija|mudar|mude|renomear|renomeie)\s+"
            r"|(?:a\s+|o\s+)?(?:descri[cç][aã]o|nome)\s+(?:de\s+|do\s+|da\s+)?"
            r"|(?:o\s+|a\s+|meu\s+|minha\s+)?(?:gastos?|despesas?|rendas?|receitas?)\s+fix[oa]s?\s*(?:de\s+|da\s+|do\s+)?"
            r"|\b(?:id|item|registro|#)\s*\d+\b|\bpara\s+.*$|\bdia\s+\d{1,2}\b|\d+(?:[.,]\d{1,2})?",
            " ",
            texto_lower
        )
        termo_edicao = re.sub(r"\s+", " ", termo_edicao).strip()
        return _executar_acao_estruturada(usuario_id, texto, {
            "intencao": "editar_transacao",
            "transacao_id": tid,
            "termo_busca": termo_edicao or None,
            "nova_descricao": nova_desc_local,
            "valor": valor,
            "dia_mes": dia_mes
        }, resumo)

    # 4B. Consultar ou Iniciar Cadastro de Gastos/Rendas Fixas sem valor
    escopo_fixo = _detectar_escopo_fixo(texto)
    if escopo_fixo is not None and not valor:
        eh_renda_f = escopo_fixo == "renda" or any(r in texto_lower for r in ["salario", "salário", "renda", "recebo", "bolsa", "aposentadoria"])
        tipo_f = "receita" if eh_renda_f else "despesa"
        desc_f = limpar_descricao(texto, tipo=tipo_f)
        tem_verbo_cad = bool(re.search(r"\b(?:registrar|registre|cadastrar|cadastre|cadastra|adicionar|adicione|adiciona|lancar|lance|criar|crie|todo\s+dia|todo\s+mes)\b", _normalizar(texto)))
        if desc_f and (tem_verbo_cad or dia_mes is not None):
            return _executar_acao_estruturada(usuario_id, texto, {
                "intencao": "cadastrar_renda_fixa" if eh_renda_f else "cadastrar_gasto_fixo",
                "valor": None,
                "dia_mes": dia_mes or (5 if eh_renda_f else 10),
                "categoria": inferir_categoria(f"{desc_f} {texto}", tipo_f),
                "descricao": desc_f
            }, resumo)
        return _executar_acao_estruturada(usuario_id, texto, {
            "intencao": "consultar_fixos",
            "termo_busca": escopo_fixo
        }, resumo)

    # 5. Consultar Categoria ou Item Específico ("extrato alimentacao", "extrato transporte", "quanto gastei em padaria")
    termo_especifico = _extrair_termo_consulta_extrato(texto)
    if termo_especifico:
        return _executar_acao_estruturada(usuario_id, texto, {
            "intencao": "consultar_categoria",
            "termo_busca": termo_especifico
        }, resumo)

    # 6. Consultar Saldo / Extrato Geral
    if any(p in texto_lower for p in ["saldo", "extrato", "resumo", "quanto eu tenho"]):
        return _executar_acao_estruturada(usuario_id, texto, {"intencao": "consultar_saldo"}, resumo)

    # 1. [FIX #2] Aconselhamento / Viabilidade ("posso comprar...", "dá pra pedir um lanche de 70 hoje?", "dá pra comprar pizza")
    if eh_pergunta_viabilidade(texto) or eh_mensagem_interrogativa(texto):
        desc_compra = limpar_descricao(texto, tipo="despesa")
        return _executar_acao_estruturada(usuario_id, texto, {
            "intencao": "aconselhamento",
            "valor": valor,
            "categoria": inferir_categoria(f"{desc_compra} {texto}", "despesa"),
            "descricao": desc_compra
        }, resumo)

    # 3. [FIX #6] Cadastrar Renda Fixa ou Gasto Fixo Recorrente SOMENTE em comandos explícitos de recorrência
    if valor and eh_cadastro_recorrente(texto):
        polaridade = detectar_polaridade(texto)
        eh_renda_fixa = polaridade == "receita" or any(
            r in texto_lower for r in ["salario", "salário", "renda", "recebo", "bolsa", "aposentadoria"]
        )
        tipo_fixo = "receita" if eh_renda_fixa else "despesa"
        desc_fixo = limpar_descricao(texto, tipo=tipo_fixo) or ("Salário" if eh_renda_fixa else "Gasto Fixo")
        return _executar_acao_estruturada(usuario_id, texto, {
            "intencao": "cadastrar_renda_fixa" if eh_renda_fixa else "cadastrar_gasto_fixo",
            "valor": valor,
            "dia_mes": dia_mes or (5 if eh_renda_fixa else 10),
            "categoria": inferir_categoria(f"{desc_fixo} {texto}", tipo_fixo),
            "descricao": desc_fixo
        }, resumo)

    # [FIX #1 / #3 / #6] Polaridade e limpeza semântica para transações variáveis
    polaridade = detectar_polaridade(texto)
    eh_receita = polaridade == "receita" or (polaridade is None and _tem_palavra_receita(texto))
    tipo_var = "receita" if eh_receita else "despesa"
    desc_limpa = limpar_descricao(texto, tipo=tipo_var)

    # 8. Ambiguidade ou Falta apenas o valor ("gastei 50", "gasto 10", "gasto pizza", "comprei uma pizza")
    tem_gatilho_gasto_ganho = bool(re.search(r"\b(?:gastos?|despesas?|receitas?|ganhos?)\b", _normalizar(texto)))
    if (valor and not desc_limpa) or (
        not valor and (
            polaridade is not None
            or (desc_limpa and (tem_gatilho_gasto_ganho or inferir_categoria(desc_limpa, tipo_var) != "Outros"))
        )
    ):
        return _executar_acao_estruturada(usuario_id, texto, {
            "intencao": "ambiguidade",
            "valor": valor,
            "descricao": desc_limpa,
            "categoria": inferir_categoria(f"{desc_limpa} {texto}", tipo_var)
        }, resumo)

    # 2A. Registrar Receita Variável ("recebi 300 de freela", "me pagaram 75 que estavam devendo", "comissao hoje 150")
    if valor and eh_receita and desc_limpa:
        return _executar_acao_estruturada(usuario_id, texto, {
            "intencao": "registrar_receita",
            "valor": valor,
            "categoria": inferir_categoria(f"{desc_limpa} {texto}", "receita"),
            "descricao": desc_limpa
        }, resumo)

    # 2B. Registrar Despesa Variável ("gastei 50 reais na padaria", "lanche 50", "paguei 89,90 na mensalidade da academia")
    if valor and not COMANDO_EXCLUSAO_REGEX.match(texto_lower) and desc_limpa:
        return _executar_acao_estruturada(usuario_id, texto, {
            "intencao": "registrar_despesa",
            "valor": valor,
            "categoria": inferir_categoria(f"{desc_limpa} {texto}", "despesa"),
            "descricao": desc_limpa
        }, resumo)

    return {
        "intencao": "conversa_geral",
        "transacao_registrada": False,
        "resumo": resumo,
        "resposta": (
            f"Olá! Seu saldo disponível é de *R$ {resumo['saldo']:.2f}*.\n\n"
            f"Você pode enviar comandos como:\n"
            f"• *Gasto/Ganho:* `Gastei 50 reais na padaria` ou `Recebi 300 de freela`\n"
            f"• *Fixos:* `Aluguel todo dia 10 de 1500` ou `Salário dia 5 4000 reais`\n"
            f"• *Consulta por item/categoria:* `Quanto gastei em padaria?` ou `Extrato em alimentação`\n"
            f"• *Editar ou Apagar:* `Editar padaria para 35 reais` ou `apague 26`\n"
            f"• *Teto de Gastos e Gráficos:* `Teto Alimentação 600` ou `Me manda o gráfico`"
        )
    }