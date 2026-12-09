
import requests
import re
import ast
import time
import os
import threading

from datetime import datetime
from zoneinfo import ZoneInfo
from collections import defaultdict, Counter
from statistics import mean
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from flask import Flask, Response, jsonify

from jinja2 import (
    Environment,
    FileSystemLoader,
    select_autoescape,
    StrictUndefined
)


# ==========================================
# CONFIGURAÇÃO DO FLASK
# ==========================================

app = Flask(__name__)

# Evita execuções simultâneas no mesmo processo.
execucao_lock = threading.Lock()


# ==========================================
# CONFIGURAÇÕES DO SCRAPER
# ==========================================

# 1 = Todas as capitais
# 2 = Amarelo, laranja e vermelho
# 3 = Laranja e vermelho
# 4 = Apenas vermelho

NIVEL_MINIMO_EXIBICAO = 2

INCLUIR_RECORDES_HISTORICOS = True

BASE_URL = 'https://info.dengue.mat.br'

tz_brasilia = ZoneInfo('America/Sao_Paulo')

INTERVALO_REQUISICOES = 1

PASTA_PROJETO = Path(__file__).resolve().parent


# ==========================================
# CONSTANTES
# ==========================================

capitais = {
    'AC': ('Rio Branco', 1200401),
    'AL': ('Maceió', 2704302),
    'AP': ('Macapá', 1600303),
    'AM': ('Manaus', 1302603),
    'BA': ('Salvador', 2927408),
    'CE': ('Fortaleza', 2304400),
    'DF': ('Brasília', 5300108),
    'ES': ('Vitória', 3205309),
    'GO': ('Goiânia', 5208707),
    'MA': ('São Luís', 2111300),
    'MT': ('Cuiabá', 5103403),
    'MS': ('Campo Grande', 5002704),
    'MG': ('Belo Horizonte', 3106200),
    'PA': ('Belém', 1501402),
    'PB': ('João Pessoa', 2507507),
    'PR': ('Curitiba', 4106902),
    'PE': ('Recife', 2611606),
    'PI': ('Teresina', 2211001),
    'RJ': ('Rio de Janeiro', 3304557),
    'RN': ('Natal', 2408102),
    'RS': ('Porto Alegre', 4314902),
    'RO': ('Porto Velho', 1100205),
    'RR': ('Boa Vista', 1400100),
    'SC': ('Florianópolis', 4205407),
    'SP': ('São Paulo', 3550308),
    'SE': ('Aracaju', 2800308),
    'TO': ('Palmas', 1721000)
}

niveis_alerta = {
    1: 'Verde',
    2: 'Amarelo',
    3: 'Laranja',
    4: 'Vermelho'
}

emojis_alerta = {
    1: '🟢',
    2: '🟡',
    3: '🟠',
    4: '🔴'
}

cores_alerta = {
    1: '#16803C',
    2: '#B59B00',
    3: '#F07800',
    4: '#C8102E'
}


# ==========================================
# FORMATAÇÃO
# ==========================================

def formatar_numero(valor):

    if valor is None:
        return 'n/d'

    arredondado = Decimal(str(valor)).quantize(
        Decimal('1'),
        rounding=ROUND_HALF_UP
    )

    return f'{int(arredondado):,}'.replace(',', '.')


def formatar_decimal(valor):

    if valor is None:
        return 'n/d'

    return f'{valor:.2f}'.replace('.', ',')


def formatar_percentual(valor):

    if valor is None:
        return 'n/d'

    return f'{valor:+.1f}%'.replace('.', ',')


def formatar_semana(se):

    return f'{se % 100:02d}/{se // 100}'


# ==========================================
# EXTRAÇÃO DOS MAPAS ESTADUAIS
# ==========================================

def obter_mapa_estado(uf):

    url = f'{BASE_URL}/alerta/{uf}/dengue'

    resposta = requests.get(
        url,
        timeout=30
    )

    resposta.raise_for_status()

    html = resposta.text

    # Extrai os dicionários JavaScript
    # incorporados ao HTML.

    def extrair_dicionario(nome):

        match = re.search(
            rf'var\s+{re.escape(nome)}\s*=\s*'
            rf'(\{{.*?\}})\s*;',
            html,
            re.DOTALL
        )

        if not match:

            raise ValueError(
                f'Dicionário {nome} não encontrado.'
            )

        resultado = ast.literal_eval(
            match.group(1)
        )

        if not isinstance(resultado, dict):

            raise ValueError(
                f'Dicionário {nome} inválido.'
            )

        return resultado

    municipios = extrair_dicionario('mun_dict')
    alertas = extrair_dicionario('alerta')

    if not alertas:

        raise ValueError(
            'Mapa sem dados de alerta.'
        )

    # --- SEMANA EPIDEMIOLÓGICA ---

    referencia = re.search(
        r'Total de casos de arboviroses '
        r'na semana\s+(\d{6})',
        html
    )

    if not referencia:

        raise ValueError(
            'Semana epidemiológica não encontrada.'
        )

    se = int(referencia.group(1))

    if not 1 <= se % 100 <= 53:

        raise ValueError(
            'Semana epidemiológica inválida.'
        )

    # --- VALIDAÇÃO DA LEGENDA ---

    legenda = re.search(
        r'alertLevels\s*=\s*\[(.*?)\]',
        html,
        re.DOTALL
    )

    if not legenda:

        raise ValueError(
            'Legenda não encontrada.'
        )

    nomes_legenda = re.findall(
        r"""name\s*:\s*['"]([^'"]+)['"]""",
        legenda.group(1)
    )

    legenda_esperada = [
        'Baixo Risco',
        'Atenção',
        'Transmissão',
        'Epidemia'
    ]

    if (
        [n.strip().casefold() for n in nomes_legenda]
        != [n.casefold() for n in legenda_esperada]
    ):

        raise ValueError(
            'Legenda diferente da esperada.'
        )

    # --- VALIDAÇÃO DOS ALERTAS ---

    if any(
        type(nivel) is not int
        or nivel not in (0, 1, 2, 3)
        for nivel in alertas.values()
    ):

        raise ValueError(
            'Códigos de alerta inválidos.'
        )

    if not set(alertas).issubset(municipios):

        raise ValueError(
            'Existem alertas sem município identificado.'
        )

    # Padronização dos níveis:
    # Mapa: 0, 1, 2, 3
    # Scraper: 1, 2, 3, 4

    alertas_padronizados = {
        codigo: nivel + 1
        for codigo, nivel in alertas.items()
    }

    contagem = Counter(
        alertas_padronizados.values()
    )

    # --- ALERTA DA CAPITAL ---

    nome_capital, codigo_capital = capitais[uf]

    nivel_capital = alertas_padronizados.get(
        codigo_capital
    )

    # --- MUNICÍPIOS EM ALERTA VERMELHO ---

    vermelhos = []

    for codigo, nivel in alertas_padronizados.items():

        if nivel == 4:

            nome = municipios.get(codigo)

            if not isinstance(nome, str) or not nome.strip():

                raise ValueError(
                    f'Nome inválido para município {codigo}.'
                )

            vermelhos.append({
                'municipio': nome,
                'codigo': codigo,
                'uf': uf,
                'url_fonte': (
                    f'{BASE_URL}/report/'
                    f'{uf}/{codigo}/{se}'
                )
            })

    vermelhos.sort(
        key=lambda r: r['municipio'].casefold()
    )

    return {
        'uf': uf,
        'se': se,
        'cadastrados': len(municipios),
        'classificados': len(alertas),
        'sem_classificacao': len(
            set(municipios) - set(alertas)
        ),
        'alertas': contagem,
        'capital': nome_capital,
        'nivel_capital': nivel_capital,
        'vermelhos': vermelhos,
        'url_fonte': url
    }


# ==========================================
# EXTRAÇÃO DA API MUNICIPAL
# ==========================================

def obter_dados_dengue(codigo_ibge):

    url = f'{BASE_URL}/api/alertcity'

    params = {
        'geocode': codigo_ibge,
        'disease': 'dengue',
        'format': 'json',
        'ew_start': 1,
        'ew_end': 53,
        'ey_start': 1990,
        'ey_end': datetime.now(tz_brasilia).year
    }

    resposta = requests.get(
        url,
        params=params,
        timeout=90
    )

    resposta.raise_for_status()

    dados = resposta.json()

    if not isinstance(dados, list) or not dados:

        raise ValueError(
            'API sem registros disponíveis.'
        )

    return dados


# ==========================================
# PROCESSAMENTO DAS CAPITAIS
# ==========================================

def extrair_indicadores(
    dados,
    capital,
    codigo,
    uf,
    se_referencia,
    nivel_mapa
):

    if not dados:

        raise ValueError(
            'Nenhum dado encontrado.'
        )

    semanas = [
        r['SE'] for r in dados
    ]

    if len(semanas) != len(set(semanas)):

        raise ValueError(
            'Existem semanas duplicadas.'
        )

    # Seleciona exatamente a semana
    # epidemiológica do mapa estadual.

    registros_referencia = [
        r for r in dados
        if r['SE'] == se_referencia
    ]

    if len(registros_referencia) != 1:

        raise ValueError(
            'Semana de referência do mapa '
            'não encontrada na API.'
        )

    ultimo = registros_referencia[0]

    ano_atual = se_referencia // 100
    semana_atual = se_referencia % 100

    dados_por_ano = defaultdict(list)

    for registro in dados:

        ano = registro['SE'] // 100

        if ano <= ano_atual:

            dados_por_ano[ano].append(
                registro
            )

    # --- ACUMULADOS DE CASOS PROVÁVEIS ---

    acumulados = {}

    for ano, registros in dados_por_ano.items():

        periodo = [
            r for r in registros
            if r['SE'] % 100 <= semana_atual
        ]

        semanas_periodo = [
            r['SE'] % 100
            for r in periodo
        ]

        valores = [
            r['casprov']
            for r in periodo
            if r.get('casprov') is not None
        ]

        periodo_completo = (
            sorted(semanas_periodo)
            == list(range(1, semana_atual + 1))
            and len(valores) == semana_atual
        )

        if periodo_completo:

            acumulados[ano] = sum(valores)

    acumulado_atual = acumulados.get(
        ano_atual
    )

    acumulado_anterior = acumulados.get(
        ano_atual - 1
    )

    # --- VARIAÇÃO ANUAL ---

    variacao_anual = None

    if (
        acumulado_atual is not None
        and acumulado_anterior is not None
        and acumulado_anterior > 0
    ):

        variacao_anual = (
            acumulado_atual
            / acumulado_anterior - 1
        ) * 100

    # --- MÉDIA E RECORDE HISTÓRICO ---

    historicos = {
        ano: valor
        for ano, valor in acumulados.items()
        if ano < ano_atual
    }

    media_historica = None
    recorde_historico = None
    ano_recorde = None
    novo_recorde = False

    if historicos:

        media_historica = mean(
            historicos.values()
        )

        ano_recorde = max(
            historicos,
            key=historicos.get
        )

        recorde_historico = historicos[
            ano_recorde
        ]

        if acumulado_atual is not None:

            novo_recorde = (
                acumulado_atual
                > recorde_historico
            )

    inicio_serie = min(dados_por_ano)

    serie_incompleta = (
        sorted(historicos)
        != list(range(inicio_serie, ano_atual))
    )

    return {
        'municipio': capital,
        'codigo': codigo,
        'uf': uf,
        'se': se_referencia,
        'semana': semana_atual,
        'ano': ano_atual,

        # Alerta exclusivamente do mapa estadual.

        'nivel': nivel_mapa,

        # Indicadores provenientes da API.

        'casos_estimados': ultimo.get('casos_est'),
        'estimativa_minima': ultimo.get('casos_est_min'),
        'estimativa_maxima': ultimo.get('casos_est_max'),
        'incidencia': ultimo.get('p_inc100k'),

        'acumulado_atual': acumulado_atual,
        'acumulado_anterior': acumulado_anterior,
        'variacao_anual': variacao_anual,

        'media_historica': media_historica,
        'recorde_historico': recorde_historico,
        'ano_recorde': ano_recorde,
        'novo_recorde': novo_recorde,

        'inicio_serie': inicio_serie,
        'serie_incompleta': serie_incompleta,

        'versao_modelo': ultimo.get('versao_modelo'),

        'url_fonte': (
            f'{BASE_URL}/report/'
            f'{uf}/{codigo}/{se_referencia}'
        )
    }


# ==========================================
# FILTRO DAS CAPITAIS
# ==========================================

def deve_exibir(info):

    nivel = info['nivel']

    if nivel not in niveis_alerta:

        return True

    if nivel >= NIVEL_MINIMO_EXIBICAO:

        return True

    if (
        INCLUIR_RECORDES_HISTORICOS
        and info['novo_recorde']
    ):

        return True

    return False


def selecionar_capitais(resultados):

    selecionadas = [
        info for info in resultados
        if deve_exibir(info)
    ]

    selecionadas.sort(
        key=lambda r: (
            r['nivel']
            if r['nivel'] in niveis_alerta
            else 0,

            r['incidencia']
            if r['incidencia'] is not None
            else -1
        ),
        reverse=True
    )

    return selecionadas


# ==========================================
# GERAÇÃO DO RELATÓRIO EM TEXTO
# ==========================================

def gerar_relatorio(
    mapas,
    resultados,
    erros_mapas,
    erros_capitais
):

    if not mapas:

        raise RuntimeError(
            'Nenhum mapa estadual processado.'
        )

    referencias = {
        mapa['se']
        for mapa in mapas
    }

    if len(referencias) != 1:

        raise RuntimeError(
            'Mapas estaduais com semanas '
            'epidemiológicas diferentes.'
        )

    se = next(iter(referencias))

    linhas = [
        '🦟 ÁGUA PARADA',
        'Monitoramento da dengue no Brasil',
        '',
        f'Semana epidemiológica {formatar_semana(se)}',
        f"Extração: {datetime.now(tz_brasilia).strftime('%d/%m/%Y')}"
    ]

    def adicionar_contagem(contagem):

        for nivel in range(1, 5):

            emoji = emojis_alerta[nivel]
            nome = niveis_alerta[nivel]

            quantidade = formatar_numero(
                contagem[nivel]
            )

            linhas.append(
                f'{emoji} {nome}: {quantidade}'
            )

    # --- PANORAMA NACIONAL ---

    linhas.extend([
        '',
        'PANORAMA NACIONAL',
        ''
    ])

    contagem_nacional = Counter()

    for mapa in mapas:

        contagem_nacional.update(
            mapa['alertas']
        )

    adicionar_contagem(
        contagem_nacional
    )

    total_classificados = sum(
        mapa['classificados']
        for mapa in mapas
    )

    total_sem_classificacao = sum(
        mapa['sem_classificacao']
        for mapa in mapas
    )

    linhas.extend([
        '',
        f'{formatar_numero(total_classificados)} '
        f'localidades classificadas em '
        f'{len(mapas)}/27 UFs.'
    ])

    if total_sem_classificacao:

        linhas.append(
            f'Localidades sem classificação: '
            f'{formatar_numero(total_sem_classificacao)}'
        )

    if erros_mapas:

        linhas.append(
            '⚠️ Panorama nacional parcial. '
            'Dados indisponíveis: '
            + ', '.join(erros_mapas)
        )

    # --- MUNICÍPIOS EM ALERTA VERMELHO ---

    linhas.extend([
        '',
        '🔴 MUNICÍPIOS EM ALERTA VERMELHO',
        ''
    ])

    mapas_vermelhos = [
        mapa for mapa in mapas
        if mapa['vermelhos']
    ]

    if mapas_vermelhos:

        for mapa in sorted(
            mapas_vermelhos,
            key=lambda r: r['uf']
        ):

            nomes = ', '.join(
                municipio['municipio']
                for municipio in mapa['vermelhos']
            )

            linhas.append(
                f"{mapa['uf']}: {nomes}."
            )

            linhas.append(
                f"Mapa: {mapa['url_fonte']}"
            )

    else:

        linhas.append(
            'Nenhum município em alerta vermelho '
            'nos mapas consultados.'
        )

    # --- PANORAMA DAS CAPITAIS ---

    linhas.extend([
        '',
        'PANORAMA DAS CAPITAIS',
        ''
    ])

    contagem_capitais = Counter(
        mapa['nivel_capital']
        for mapa in mapas
    )

    adicionar_contagem(
        contagem_capitais
    )

    capitais_classificadas = sum(
        contagem_capitais[nivel]
        for nivel in range(1, 5)
    )

    capitais_sem_classificacao = (
        27 - capitais_classificadas
    )

    if capitais_sem_classificacao:

        linhas.append(
            f'⚪ Sem classificação: '
            f'{capitais_sem_classificacao}'
        )

    selecionadas = selecionar_capitais(
        resultados
    )

    linhas.extend([
        '',
        f'{capitais_classificadas}/27 '
        'capitais classificadas.',

        f'{len(resultados)}/27 '
        'capitais com indicadores disponíveis.',

        f'{len(selecionadas)} capitais detalhadas.'
    ])

    if not selecionadas:

        linhas.extend([
            '',
            'Nenhuma capital com indicadores disponíveis '
            'atende aos critérios de exibição.'
        ])

    # --- DETALHAMENTO DAS CAPITAIS ---

    for info in selecionadas:

        emoji = emojis_alerta.get(
            info['nivel'],
            '⚪'
        )

        nome = info['municipio'].upper()

        linhas.extend([
            '',
            f'{emoji} {nome}'
        ])

        if info['novo_recorde']:

            linhas.append(
                '🏆 Novo recorde na série disponível.'
            )

        estimativa = formatar_numero(
            info['casos_estimados']
        )

        incidencia = formatar_decimal(
            info['incidencia']
        )

        atual = formatar_numero(
            info['acumulado_atual']
        )

        anterior = formatar_numero(
            info['acumulado_anterior']
        )

        variacao = formatar_percentual(
            info['variacao_anual']
        )

        media = formatar_numero(
            info['media_historica']
        )

        recorde = formatar_numero(
            info['recorde_historico']
        )

        ano_anterior = info['ano'] - 1

        linhas.append(
            f'Estimativa semanal – {estimativa} '
            f'notificações ({incidencia} '
            f'por 100 mil habitantes)'
        )

        linhas.append(
            f'Acumulado anual – {atual} casos prováveis '
            f'(vs. {anterior} em {ano_anterior}; '
            f'{variacao})'
        )

        linhas.append(
            f'Média histórica – {media} casos prováveis'
        )

        if info['recorde_historico'] is not None:

            rotulo = (
                'Recorde anterior'
                if info['novo_recorde']
                else 'Recorde histórico'
            )

            linhas.append(
                f"{rotulo} – {recorde} casos prováveis "
                f"({info['ano_recorde']})"
            )

        else:

            linhas.append(
                'Recorde histórico – n/d'
            )

        if info['serie_incompleta']:

            linhas.append(
                'Atenção: série histórica '
                'com períodos incompletos.'
            )

    # --- RODAPÉ ---

    linhas.extend([
        '',
        '----------------------------------------',
        'Fonte: InfoDengue.',
        'https://info.dengue.mat.br/'
    ])

    inicios = {
        info['inicio_serie']
        for info in resultados
    }

    if len(inicios) == 1:

        linhas.append(
            f'Série histórica desde {min(inicios)}.'
        )

    elif inicios:

        linhas.append(
            'Início da série histórica '
            'variável por capital.'
        )

    linhas.extend([
        'Alertas dos mapas estaduais e indicadores '
        'extraídos ou calculados a partir da API municipal.',

        'Comparações de casos prováveis até a mesma '
        'semana epidemiológica de cada ano.',

        'Dados sujeitos a revisões.'
    ])

    if erros_capitais:

        linhas.extend([
            '',
            '⚠️ Capitais com indicadores indisponíveis:',
            ', '.join(erros_capitais)
        ])

    return '\n'.join(linhas)


# ==========================================
# GERAÇÃO DO RELATÓRIO HTML
# ==========================================

def gerar_relatorio_html(
    mapas,
    resultados,
    erros_mapas,
    erros_capitais
):

    referencias = {
        mapa['se'] for mapa in mapas
    }

    if len(referencias) != 1:

        raise ValueError(
            'Semana epidemiológica inconsistente.'
        )

    se = next(iter(referencias))

    # --- PANORAMA NACIONAL ---

    contagem_nacional = Counter()

    for mapa in mapas:

        contagem_nacional.update(
            mapa['alertas']
        )

    panorama_nacional = [
        {
            'nome': niveis_alerta[nivel],

            'quantidade': formatar_numero(
                contagem_nacional[nivel]
            ),

            'cor': cores_alerta[nivel]
        }
        for nivel in range(1, 5)
    ]

    total_localidades = sum(
        mapa['classificados']
        for mapa in mapas
    )

    total_sem_classificacao = sum(
        mapa['sem_classificacao']
        for mapa in mapas
    )

    avisos_nacionais = []

    if erros_mapas:

        avisos_nacionais.append(
            'Panorama parcial. Dados indisponíveis: '
            + ', '.join(erros_mapas)
        )

    if total_sem_classificacao:

        avisos_nacionais.append(
            f'{formatar_numero(total_sem_classificacao)} '
            'localidades sem classificação.'
        )

    aviso_nacional = ' '.join(
        avisos_nacionais
    )

    # --- MUNICÍPIOS EM ALERTA VERMELHO ---

    municipios_vermelhos = []

    for mapa in sorted(
        mapas,
        key=lambda r: r['uf']
    ):

        if mapa['vermelhos']:

            municipios_vermelhos.append({
                'uf': mapa['uf'],

                'url_fonte': mapa['url_fonte'],

                'nomes': [
                    municipio['municipio']
                    for municipio in mapa['vermelhos']
                ]
            })

    # --- PANORAMA DAS CAPITAIS ---

    contagem_capitais = Counter(
        mapa['nivel_capital']
        for mapa in mapas
    )

    panorama_capitais = [
        {
            'nome': niveis_alerta[nivel],

            'quantidade': formatar_numero(
                contagem_capitais[nivel]
            ),

            'cor': cores_alerta[nivel]
        }
        for nivel in range(1, 5)
    ]

    capitais_classificadas = sum(
        contagem_capitais[nivel]
        for nivel in range(1, 5)
    )

    avisos_capitais = []

    if capitais_classificadas < 27:

        avisos_capitais.append(
            f'{27 - capitais_classificadas} '
            'capital(is) sem classificação.'
        )

    if erros_capitais:

        avisos_capitais.append(
            'Indicadores indisponíveis: '
            + ', '.join(erros_capitais)
        )

    aviso_capitais = ' '.join(
        avisos_capitais
    )

    # --- FILTRO E ORDENAÇÃO ---

    selecionadas = selecionar_capitais(
        resultados
    )

    # --- INDICADORES DAS CAPITAIS ---

    capitais_html = []

    for info in selecionadas:

        nivel = info['nivel']

        capitais_html.append({

            'nome': info['municipio'].upper(),

            'emoji': emojis_alerta.get(
                nivel, '⚪'
            ),

            'cor': cores_alerta.get(
                nivel, '#555555'
            ),

            'estimativa': formatar_numero(
                info['casos_estimados']
            ),

            'incidencia': formatar_decimal(
                info['incidencia']
            ),

            'acumulado': formatar_numero(
                info['acumulado_atual']
            ),

            'anterior': formatar_numero(
                info['acumulado_anterior']
            ),

            'ano_anterior': info['ano'] - 1,

            'variacao': formatar_percentual(
                info['variacao_anual']
            ),

            'media': formatar_numero(
                info['media_historica']
            ),

            'recorde': formatar_numero(
                info['recorde_historico']
            ),

            'ano_recorde': info['ano_recorde'],

            'rotulo_recorde': (
                'Recorde anterior'
                if info['novo_recorde']
                else 'Recorde histórico'
            ),

            'novo_recorde': info['novo_recorde'],

            'serie_incompleta': info['serie_incompleta'],

            'url_fonte': info['url_fonte']
        })

    # --- RODAPÉ METODOLÓGICO ---

    inicios = {
        info['inicio_serie']
        for info in resultados
    }

    if len(inicios) == 1:

        texto_serie_historica = (
            f'Série histórica desde {min(inicios)}.'
        )

    elif inicios:

        texto_serie_historica = (
            'Início da série histórica variável por capital.'
        )

    else:

        texto_serie_historica = (
            'Série histórica indisponível.'
        )

    versoes_modelo = sorted({
        str(info['versao_modelo'])
        for info in resultados
        if info['versao_modelo']
    })

    # --- CONFIGURAÇÃO DO JINJA2 ---

    ambiente = Environment(

        loader=FileSystemLoader(
            str(PASTA_PROJETO)
        ),

        autoescape=select_autoescape(
            ['html', 'xml']
        ),

        undefined=StrictUndefined
    )

    template = ambiente.get_template(
        'relatorio.html'
    )

    # --- PREENCHIMENTO DO TEMPLATE ---

    html = template.render(

        semana_referencia=formatar_semana(se),

        data_extracao=datetime.now(
            tz_brasilia
        ).strftime('%d/%m/%Y'),

        panorama_nacional=panorama_nacional,

        total_localidades=formatar_numero(
            total_localidades
        ),

        total_ufs=len(mapas),

        aviso_nacional=aviso_nacional,

        municipios_vermelhos=municipios_vermelhos,

        panorama_capitais=panorama_capitais,

        capitais_classificadas=capitais_classificadas,

        capitais_detalhadas=len(capitais_html),

        aviso_capitais=aviso_capitais,

        capitais=capitais_html,

        texto_serie_historica=texto_serie_historica,

        versoes_modelo=versoes_modelo
    )

    return html


# ==========================================
# PIPELINE PRINCIPAL
# ==========================================

def run():

    mapas = []
    resultados = []

    erros_mapas = []
    erros_capitais = []

    inicio_execucao = time.monotonic()

    # ======================================
    # ETAPA 1: CONSULTA DOS MAPAS
    # ======================================

    print(
        'CONSULTANDO OS MAPAS DAS 27 UFs\n',
        flush=True
    )

    for uf in sorted(capitais):

        try:

            print(
                f'Consultando mapa de {uf}...',
                flush=True
            )

            mapa = obter_mapa_estado(uf)

            mapas.append(mapa)

            print(
                f"  SE {mapa['se']} | "
                f"{mapa['classificados']} localidades | "
                f"{len(mapa['vermelhos'])} em vermelho",
                flush=True
            )

        except Exception as erro:

            erros_mapas.append(uf)

            print(
                f'ERRO no mapa de {uf}: {erro}',
                flush=True
            )

        time.sleep(
            INTERVALO_REQUISICOES
        )

    if not mapas:

        raise RuntimeError(
            'Nenhum mapa estadual disponível.'
        )

    referencias = {
        mapa['se']
        for mapa in mapas
    }

    if len(referencias) != 1:

        raise RuntimeError(
            'Mapas com semanas epidemiológicas '
            f'diferentes: {sorted(referencias)}'
        )

    se_referencia = next(
        iter(referencias)
    )

    mapas_por_uf = {
        mapa['uf']: mapa
        for mapa in mapas
    }

    print(
        '\nSemana de referência definida pelos mapas: '
        f'{formatar_semana(se_referencia)}',
        flush=True
    )

    # ======================================
    # ETAPA 2: CONSULTA DAS CAPITAIS
    # ======================================

    print(
        '\nCONSULTANDO AS 27 CAPITAIS\n',
        flush=True
    )

    for uf, (capital, codigo) in capitais.items():

        try:

            print(
                f'Consultando {capital}...',
                flush=True
            )

            mapa = mapas_por_uf.get(uf)

            nivel_mapa = (
                mapa['nivel_capital']
                if mapa is not None
                else None
            )

            dados = obter_dados_dengue(
                codigo
            )

            info = extrair_indicadores(
                dados,
                capital,
                codigo,
                uf,
                se_referencia,
                nivel_mapa
            )

            resultados.append(info)

        except Exception as erro:

            erros_capitais.append(capital)

            print(
                f'ERRO em {capital}: {erro}',
                flush=True
            )

        time.sleep(
            INTERVALO_REQUISICOES
        )

    # ======================================
    # ETAPA 3: RELATÓRIO EM TEXTO
    # ======================================

    relatorio = gerar_relatorio(
        mapas,
        resultados,
        erros_mapas,
        erros_capitais
    )

    print('\n' + '=' * 55)
    print(relatorio)
    print('=' * 55, flush=True)

    # ======================================
    # ETAPA 4: RELATÓRIO HTML
    # ======================================

    html = gerar_relatorio_html(
        mapas,
        resultados,
        erros_mapas,
        erros_capitais
    )

    duracao = time.monotonic() - inicio_execucao

    print(
        f'\nRelatório gerado em {duracao:.1f} segundos.',
        flush=True
    )

    return relatorio, html


# ==========================================
# ROTAS DO FLASK
# ==========================================

@app.route('/', methods=['GET'])
def home():

    return jsonify({
        'projeto': 'Água Parada',
        'status': 'online',
        'monitoramento': 'Dengue',
        'rota_relatorio': '/dengue'
    })


@app.route('/dengue', methods=['GET'])
def dengue():

    # Impede que duas execuções simultâneas
    # sobrecarreguem o scraper no mesmo processo.

    if not execucao_lock.acquire(blocking=False):

        return jsonify({
            'status': 'ocupado',
            'mensagem': 'Já existe uma execução em andamento.'
        }), 409

    try:

        relatorio, html = run()

        return Response(
            html,
            content_type='text/html; charset=utf-8',
            headers={
                'Cache-Control': 'no-store'
            }
        )

    except Exception:

        app.logger.exception(
            'Erro durante a geração do relatório.'
        )

        return jsonify({
            'status': 'erro',
            'mensagem': 'Não foi possível gerar o relatório. Consulte os logs.'
        }), 500

    finally:

        execucao_lock.release()


# ==========================================
# EXECUÇÃO LOCAL
# ==========================================

if __name__ == '__main__':

    porta = int(
        os.environ.get('PORT', 5000)
    )

    app.run(
        host='0.0.0.0',
        port=porta,
        debug=False
    )
