from datetime import date
import math
import re
from app.models import LimiteLegal, normalizar_texto, sanitizar_float
from app.services import _calcular_impactos_rio_medicoes, listar_laudos_sessao
from app.utils import gerar_rotulos_campanhas


_HORIZONTE_MIN = 1
_HORIZONTE_MAX = 6
_HORIZONTE_PADRAO = 3


def _normalizar_horizonte(valor) -> int:
    """Restringe o horizonte de projeção entre 1 e 6 meses."""
    try:
        h = int(valor)
    except (TypeError, ValueError):
        return _HORIZONTE_PADRAO
    return max(_HORIZONTE_MIN, min(_HORIZONTE_MAX, h))


def _avancar_mes(ano: int, mes: int, deslocamento: int) -> tuple[int, int]:
    """Avança (ano, mês) em um número inteiro de meses tratando viradas de ano."""
    total = (ano * 12 + (mes - 1)) + deslocamento
    return total // 12, (total % 12) + 1


def _gerar_rotulos_futuros(todos_laudos: list, horizonte: int) -> list[str]:
    """Gera rótulos mensais futuros (YYYY-MM) a partir da última campanha carregada."""
    if not todos_laudos:
        hoje = date.today()
        return [f"{a:04d}-{m:02d}" for a, m in (_avancar_mes(hoje.year, hoje.month, k) for k in range(1, horizonte + 1))]

    ultimo = todos_laudos[-1]
    match_ym = re.match(r'^(\d{4})[-/](\d{2})', str(ultimo.campanha_mes or '').strip())
    if match_ym and 1 <= int(match_ym.group(2)) <= 12:
        ano_base, mes_base = int(match_ym.group(1)), int(match_ym.group(2))
    elif hasattr(ultimo.data_coleta, 'year'):
        ano_base, mes_base = ultimo.data_coleta.year, ultimo.data_coleta.month
    else:
        hoje = date.today()
        ano_base, mes_base = hoje.year, hoje.month

    return [
        f"{a:04d}-{m:02d}"
        for a, m in (_avancar_mes(ano_base, mes_base, k) for k in range(1, horizonte + 1))
    ]


def _arredondar_valor(valor: float, referencia: float | None = None) -> float:
    """Preserva casas decimais proporcionais à ordem de grandeza do parâmetro (ex.: metais-traço)."""
    base = abs(valor) if referencia is None else max(abs(valor), abs(referencia))
    if base < 0.01:
        return round(valor, 4)
    if base < 1.0:
        return round(valor, 3)
    if base < 10.0:
        return round(valor, 2)
    return round(valor, 1)


def _limitar_fisico(valor: float, min_fisico: float | None, max_fisico: float | None) -> float:
    """Mantém previsões dentro dos limites físicos plausíveis do parâmetro."""
    if min_fisico is not None and valor < min_fisico:
        valor = min_fisico
    if max_fisico is not None and valor > max_fisico:
        valor = max_fisico
    return valor


def calcular_regressao_e_previsao(
    valores: list[float | None],
    horizonte: int = _HORIZONTE_PADRAO,
    min_fisico: float | None = 0.0,
    max_fisico: float | None = None,
) -> dict:
    """
    Executa regressão linear por mínimos quadrados ordinários (OLS) sobre os pontos válidos
    da série temporal e projeta `horizonte` períodos futuros com intervalo de predição (~80%).
    """
    pontos = [
        (idx, sanitizar_float(v))
        for idx, v in enumerate(valores)
        if sanitizar_float(v) is not None
    ]
    n = len(pontos)
    total_hist = len(valores)

    if n == 0:
        return {
            'suficiente': False,
            'pontos_validos': 0,
            'slope': None,
            'intercept': None,
            'r2': None,
            'media': None,
            'minimo': None,
            'maximo': None,
            'ultimo_valor': None,
            'direcao': 'Sem Dados',
            'variacao_total_pct': None,
            'ajuste_historico': [None] * total_hist,
            'previsoes': [None] * horizonte,
            'banda_inferior': [None] * horizonte,
            'banda_superior': [None] * horizonte,
            'observacao_amostra': 'Sem medições válidas na série histórica.',
        }

    ys = [p[1] for p in pontos]
    media_y = sum(ys) / n
    min_y = min(ys)
    max_y = max(ys)
    ultimo_y = ys[-1]

    if n < 2:
        return {
            'suficiente': False,
            'pontos_validos': n,
            'slope': None,
            'intercept': ultimo_y,
            'r2': None,
            'media': _arredondar_valor(media_y),
            'minimo': _arredondar_valor(min_y),
            'maximo': _arredondar_valor(max_y),
            'ultimo_valor': _arredondar_valor(ultimo_y),
            'direcao': 'Insuficiente',
            'variacao_total_pct': None,
            'ajuste_historico': [None] * total_hist,
            'previsoes': [None] * horizonte,
            'banda_inferior': [None] * horizonte,
            'banda_superior': [None] * horizonte,
            'observacao_amostra': 'São necessárias ao menos 2 campanhas com medição para calcular tendências e previsões.',
        }

    xs = [float(p[0]) for p in pontos]
    media_x = sum(xs) / n
    s_xx = sum((x - media_x) ** 2 for x in xs)
    s_xy = sum((x - media_x) * (y - media_y) for x, y in zip(xs, ys))

    slope = (s_xy / s_xx) if s_xx > 0 else 0.0
    intercept = media_y - slope * media_x

    ss_tot = sum((y - media_y) ** 2 for y in ys)
    ss_res = sum((y - (intercept + slope * x)) ** 2 for x, y in zip(xs, ys))
    r2 = 1.0 if ss_tot == 0 else max(0.0, min(1.0, 1.0 - (ss_res / ss_tot)))

    if n > 2:
        std_err = math.sqrt(ss_res / (n - 2))
        obs_amostra = f"Regressão linear OLS calculada sobre {n} campanhas históricas."
    else:
        # Com 2 pontos há 0 graus de liberdade (ajuste exato): aplica incerteza conservadora de 10%
        std_err = max(abs(media_y) * 0.10, abs(ys[-1] - ys[0]) * 0.15, 0.01)
        obs_amostra = "Amostra inicial (2 campanhas): maior confiabilidade estatística a partir de 3 ou mais campanhas."

    # Quantil normal bilateral para intervalo de predição de ~80% com fator de alavanca crescente no horizonte
    z_fator = 1.28

    ajuste_historico = [
        _arredondar_valor(
            _limitar_fisico(intercept + slope * i, min_fisico, max_fisico),
            referencia=media_y,
        )
        for i in range(total_hist)
    ]

    previsoes = []
    banda_inf = []
    banda_sup = []
    for k in range(1, horizonte + 1):
        x_fut = float(total_hist - 1 + k)
        y_prev = intercept + slope * x_fut
        alavanca = math.sqrt(1.0 + (1.0 / n) + (((x_fut - media_x) ** 2) / s_xx if s_xx > 0 else 0.0))
        margem = z_fator * std_err * alavanca

        y_limpo = _limitar_fisico(y_prev, min_fisico, max_fisico)
        y_low = _limitar_fisico(y_prev - margem, min_fisico, max_fisico)
        y_high = _limitar_fisico(y_prev + margem, min_fisico, max_fisico)

        previsoes.append(_arredondar_valor(y_limpo, referencia=media_y))
        banda_inf.append(_arredondar_valor(min(y_low, y_limpo), referencia=media_y))
        banda_sup.append(_arredondar_valor(max(y_high, y_limpo), referencia=media_y))

    # Ignora oscilações inferiores a 1% da média por período para evitar falso ruído de direção
    limiar_estavel = max(abs(media_y) * 0.01, 1e-4)
    if slope > limiar_estavel:
        direcao = 'Alta'
    elif slope < -limiar_estavel:
        direcao = 'Queda'
    else:
        direcao = 'Estável'

    primeiro_y = ys[0]
    variacao_total_pct = (
        round(((ultimo_y - primeiro_y) / primeiro_y) * 100.0, 1)
        if primeiro_y > 0
        else None
    )

    return {
        'suficiente': True,
        'pontos_validos': n,
        'slope': _arredondar_valor(slope, referencia=media_y),
        'intercept': _arredondar_valor(intercept, referencia=media_y),
        'r2': round(r2, 3),
        'media': _arredondar_valor(media_y),
        'minimo': _arredondar_valor(min_y),
        'maximo': _arredondar_valor(max_y),
        'ultimo_valor': _arredondar_valor(ultimo_y),
        'direcao': direcao,
        'variacao_total_pct': variacao_total_pct,
        'ajuste_historico': ajuste_historico,
        'previsoes': previsoes,
        'banda_inferior': banda_inf,
        'banda_superior': banda_sup,
        'observacao_amostra': obs_amostra,
    }


def _avaliar_risco_previsao(
    regressao: dict,
    rotulos_futuros: list[str],
    limite_max: float | None = None,
    limite_min: float | None = None,
    limite_max_estrito: bool = False,
    unidade: str = '',
) -> dict:
    """
    Classifica o risco preventivo de uma série projetada frente aos limites legais.
    Identifica o primeiro mês previsto de violação ou aproximação crítica das bordas legais.
    """
    if not regressao['suficiente']:
        return {
            'nivel_risco': 'INDETERMINADO',
            'badge_classe': 'stamp-info',
            'mes_risco': None,
            'mensagem': regressao['observacao_amostra'],
        }

    if limite_max is None and limite_min is None:
        return {
            'nivel_risco': 'MONITORAMENTO',
            'badge_classe': 'stamp-info',
            'mes_risco': None,
            'mensagem': f"Parâmetro operacional com tendência de {regressao['direcao'].lower()} (sem teto legal fixo).",
        }

    def _viola(v: float) -> bool:
        if limite_max is not None:
            if (v >= limite_max) if limite_max_estrito else (v > limite_max):
                return True
        if limite_min is not None and v < limite_min:
            return True
        return False

    def _proximo_do_limite(v: float) -> bool:
        # Para parâmetros de faixa (ex.: pH 5,0 a 9,0), usa 15% da largura da faixa nas extremidades
        if limite_min is not None and limite_max is not None and limite_max > limite_min:
            margem = (limite_max - limite_min) * 0.15
            return v <= (limite_min + margem) or v >= (limite_max - margem)
        if limite_max is not None and limite_max > 0 and v >= limite_max * 0.80:
            return True
        if limite_min is not None and limite_min > 0 and v <= limite_min * 1.15:
            return True
        return False

    for mes_rot, val_prev in zip(rotulos_futuros, regressao['previsoes']):
        if val_prev is not None and _viola(val_prev):
            return {
                'nivel_risco': 'CRÍTICO',
                'badge_classe': 'stamp-violacao',
                'mes_risco': mes_rot,
                'mensagem': (
                    f"Projeção indica risco de violação legal em {mes_rot} "
                    f"(previsto: {val_prev} {unidade}). Recomenda-se ação preventiva."
                ),
            }

    ultimo = regressao['ultimo_valor']
    if ultimo is not None and _viola(ultimo):
        return {
            'nivel_risco': 'CRÍTICO',
            'badge_classe': 'stamp-violacao',
            'mes_risco': 'Atual',
            'mensagem': (
                f"Última medição já está fora do limite ({ultimo} {unidade}), "
                f"com tendência de {regressao['direcao'].lower()} nos próximos meses."
            ),
        }

    for mes_rot, val_prev in zip(rotulos_futuros, regressao['previsoes']):
        if val_prev is not None and _proximo_do_limite(val_prev):
            return {
                'nivel_risco': 'ATENÇÃO',
                'badge_classe': 'stamp-atencao',
                'mes_risco': mes_rot,
                'mensagem': (
                    f"Tendência aproxima-se da faixa limite legal em {mes_rot} "
                    f"(previsto: {val_prev} {unidade}). Acompanhar de perto."
                ),
            }

    return {
        'nivel_risco': 'ESTÁVEL',
        'badge_classe': 'stamp-conforme',
        'mes_risco': None,
        'mensagem': f"Projeção mantém margem segura dentro do padrão legal pelos próximos {len(rotulos_futuros)} mês(es).",
    }


def _limites_fisicos_parametro(nome_param: str) -> tuple[float | None, float | None]:
    """Retorna os limites físicos naturais do parâmetro (ex.: pH de 0 a 14, concentrações >= 0)."""
    norm = normalizar_texto(nome_param)
    if norm == 'ph' or 'potencial hidrogenionico' in norm:
        return 0.0, 14.0
    if norm == 'temperatura':
        return 0.0, 100.0
    return 0.0, None


def _formatar_texto_limite_p2(serie_p2: dict) -> str:
    """Formata o limite legal do parâmetro em P2 para exibição na tabela do radar."""
    lim_min = serie_p2['limite_min']
    lim_max = serie_p2['limite_max']
    if lim_min is not None and lim_max is not None:
        return f"{lim_min} a {lim_max}"
    if lim_max is not None:
        operador = '<' if serie_p2['limite_max_estrito'] else '<='
        return f"{operador} {lim_max}"
    if lim_min is not None:
        return f">= {lim_min}"
    return 'Operacional'


def _construir_serie_p2(
    nome_param: str,
    todos_laudos: list,
    mapa_regras: dict,
    rotulos_hist: list[str],
    rotulos_futuros: list[str],
    horizonte: int,
) -> dict:
    """Monta a série histórica, regressão OLS, previsão e risco para um parâmetro em P2."""
    regra = LimiteLegal.buscar_por_nome(nome_param, mapa_busca=mapa_regras) if nome_param else None
    valores = []
    unidade = regra.unidade if regra else ''
    for laudo in todos_laudos:
        m_p2 = next((m for m in laudo.medicoes if m.ponto_coleta == 'P2' and m.parametro == nome_param), None)
        valores.append(sanitizar_float(m_p2.valor_medido) if m_p2 else None)
        if not unidade and m_p2:
            unidade = m_p2.unidade or ''

    min_fis, max_fis = _limites_fisicos_parametro(nome_param)
    reg = calcular_regressao_e_previsao(valores, horizonte=horizonte, min_fisico=min_fis, max_fisico=max_fis)
    tem_limite = bool(regra and not regra.apenas_monitoramento_p2)
    lim_max = regra.limite_max_restritivo if tem_limite else None
    lim_min = regra.limite_min_restritivo if tem_limite else None
    lim_estrito = regra.limite_max_estrito if tem_limite else False
    risco = _avaliar_risco_previsao(
        reg,
        rotulos_futuros,
        limite_max=lim_max,
        limite_min=lim_min,
        limite_max_estrito=lim_estrito,
        unidade=unidade,
    )
    return {
        'parametro': nome_param,
        'unidade': unidade,
        'norma_restritiva': regra.norma_mais_restritiva if regra else 'Monitoramento',
        'limite_max': lim_max,
        'limite_min': lim_min,
        'limite_max_estrito': lim_estrito,
        'rotulos_historico': rotulos_hist,
        'rotulos_futuros': rotulos_futuros,
        'rotulos_todos': rotulos_hist + rotulos_futuros,
        'valores_historico': valores,
        'regressao': reg,
        'risco': risco,
        'tabela_previsao': [
            {'mes': rot, 'previsto': prev, 'inferior': inf, 'superior': sup}
            for rot, prev, inf, sup in zip(
                rotulos_futuros,
                reg['previsoes'],
                reg['banda_inferior'],
                reg['banda_superior'],
            )
        ],
    }


def _construir_series_eficiencia(
    todos_laudos: list,
    mapa_regras: dict,
    rotulos_futuros: list[str],
    horizonte: int,
) -> tuple[dict, float | None, list[dict]]:
    """Monta as séries projetadas de eficiência da ETE a partir dos parâmetros cadastrados no banco."""
    params_ef = sorted({r.parametro for r in mapa_regras.values() if r.calcula_eficiencia})
    for padrao_ef in ('DBO5,20', 'DQO', 'Sólidos Suspensos Totais'):
        if padrao_ef not in params_ef:
            params_ef.append(padrao_ef)

    series_ef = {}
    ef_dbo_prox = None
    itens_radar = []

    for p_ef in params_ef:
        regra_ef = LimiteLegal.buscar_por_nome(p_ef, mapa_busca=mapa_regras)
        vals_ef = []
        for laudo in todos_laudos:
            ef_item = next((e for e in laudo.eficiencias if e.parametro == p_ef), None)
            vals_ef.append(sanitizar_float(ef_item.eficiencia_percentual) if ef_item else None)
        reg_ef = calcular_regressao_e_previsao(vals_ef, horizonte=horizonte, min_fisico=0.0, max_fisico=100.0)
        meta_min = regra_ef.eficiencia_minima_pct if regra_ef else None
        risco_ef = _avaliar_risco_previsao(reg_ef, rotulos_futuros, limite_min=meta_min, unidade='%')
        series_ef[p_ef] = {
            'valores_historico': vals_ef,
            'regressao': reg_ef,
            'meta_minima': meta_min,
            'risco': risco_ef,
        }
        if p_ef == 'DBO5,20':
            ef_dbo_prox = reg_ef['previsoes'][0] if reg_ef['suficiente'] and reg_ef['previsoes'] else reg_ef['ultimo_valor']
        if meta_min is not None and reg_ef['suficiente']:
            itens_radar.append({
                'escopo': 'Eficiência ETE (P1->P2)',
                'parametro': f"Remoção {p_ef}",
                'unidade': '%',
                'ultimo_valor': reg_ef['ultimo_valor'],
                'proximo_previsto': reg_ef['previsoes'][0],
                'slope': reg_ef['slope'],
                'direcao': reg_ef['direcao'],
                'r2': reg_ef['r2'],
                'limite_texto': f">= {int(meta_min)}%",
                'nivel_risco': risco_ef['nivel_risco'],
                'badge_classe': risco_ef['badge_classe'],
                'mes_risco': risco_ef['mes_risco'],
                'mensagem': risco_ef['mensagem'],
            })

    return series_ef, ef_dbo_prox, itens_radar


def _construir_serie_rio(
    nome_param: str,
    todos_laudos: list,
    impactos_por_laudo: dict,
    mapa_regras: dict,
    rotulos_hist: list[str],
    rotulos_futuros: list[str],
    horizonte: int,
) -> dict:
    """Monta a série histórica P3/P4 e a projeção em Jusante (P4) frente à CONAMA 357 Classe 2."""
    regra = LimiteLegal.buscar_por_nome(nome_param, mapa_busca=mapa_regras) if nome_param else None
    vals_p3 = []
    vals_p4 = []
    unidade = regra.unidade if regra else ''
    for laudo in todos_laudos:
        imp_l = impactos_por_laudo.get(laudo.codigo_laudo, [])
        item = next((i for i in imp_l if i['parametro'] == nome_param), None)
        vals_p3.append(sanitizar_float(item['montante_p3']) if item else None)
        vals_p4.append(sanitizar_float(item['jusante_p4']) if item else None)
        if not unidade and item:
            unidade = item.get('unidade') or ''

    min_fis, max_fis = _limites_fisicos_parametro(nome_param)
    reg_p4 = calcular_regressao_e_previsao(vals_p4, horizonte=horizonte, min_fisico=min_fis, max_fisico=max_fis)
    lim_max_rio = regra.limite_max_conama357 if regra else None
    lim_min_rio = regra.limite_min_conama357 if regra else None
    risco_rio = _avaliar_risco_previsao(
        reg_p4,
        rotulos_futuros,
        limite_max=lim_max_rio,
        limite_min=lim_min_rio,
        unidade=unidade,
    )
    return {
        'parametro': nome_param,
        'unidade': unidade,
        'limite_classe2_texto': regra.texto_conama357 if regra else 'Não tabelado',
        'limite_max_classe2': lim_max_rio,
        'limite_min_classe2': lim_min_rio,
        'rotulos_historico': rotulos_hist,
        'rotulos_futuros': rotulos_futuros,
        'rotulos_todos': rotulos_hist + rotulos_futuros,
        'valores_p3_historico': vals_p3,
        'valores_p4_historico': vals_p4,
        'regressao_p4': reg_p4,
        'risco': risco_rio,
    }


def obter_dados_tendencias(
    parametro_p2: str = '',
    parametro_rio: str = '',
    horizonte: int = _HORIZONTE_PADRAO,
) -> dict:
    """
    Agrega séries históricas das campanhas da sessão, calcula tendências (OLS),
    previsões com faixa de predição e monta o Radar de Risco Preditivo.
    """
    h = _normalizar_horizonte(horizonte)
    todos_laudos = listar_laudos_sessao(ordem_desc=False)

    if not todos_laudos:
        return {
            'possui_dados': False,
            'possui_tendencia': False,
            'total_campanhas': 0,
            'horizonte': h,
            'filtros': {
                'parametros_p2': [],
                'parametros_rio': [],
                'parametro_p2_selecionado': '',
                'parametro_rio_selecionado': '',
                'horizonte': h,
            },
            'kpis': {},
            'serie_p2': {},
            'eficiencias_ete': {},
            'serie_rio': {},
            'radar_riscos': [],
        }

    mapa_regras = LimiteLegal.montar_mapa_busca()
    rotulos_hist = gerar_rotulos_campanhas(todos_laudos)
    rotulos_futuros = _gerar_rotulos_futuros(todos_laudos, h)
    rotulos_todos = rotulos_hist + rotulos_futuros

    params_p2_set = set()
    impactos_por_laudo = {}
    params_rio_set = set()
    for laudo in todos_laudos:
        for m in laudo.medicoes:
            if m.ponto_coleta == 'P2' and sanitizar_float(m.valor_medido) is not None:
                params_p2_set.add(m.parametro)
        imp_l = _calcular_impactos_rio_medicoes(laudo.medicoes, mapa_regras=mapa_regras)
        impactos_por_laudo[laudo.codigo_laudo] = imp_l
        for imp in imp_l:
            if sanitizar_float(imp.get('jusante_p4')) is not None:
                params_rio_set.add(imp['parametro'])

    parametros_p2 = sorted(params_p2_set)
    parametros_rio = sorted(params_rio_set)

    if parametro_p2 and parametro_p2 in params_p2_set:
        p2_sel = parametro_p2
    elif 'DBO5,20' in params_p2_set:
        p2_sel = 'DBO5,20'
    elif parametros_p2:
        p2_sel = parametros_p2[0]
    else:
        p2_sel = ''

    if parametro_rio and parametro_rio in params_rio_set:
        rio_sel = parametro_rio
    elif 'DBO5,20' in params_rio_set:
        rio_sel = 'DBO5,20'
    elif parametros_rio:
        rio_sel = parametros_rio[0]
    else:
        rio_sel = ''

    radar_riscos = []
    series_p2_cache = {}
    for p_nome in parametros_p2:
        s_p2 = _construir_serie_p2(p_nome, todos_laudos, mapa_regras, rotulos_hist, rotulos_futuros, h)
        series_p2_cache[p_nome] = s_p2
        reg = s_p2['regressao']
        risco = s_p2['risco']
        if reg['suficiente']:
            radar_riscos.append({
                'escopo': 'Efluente Tratado (P2)',
                'parametro': p_nome,
                'unidade': s_p2['unidade'],
                'ultimo_valor': reg['ultimo_valor'],
                'proximo_previsto': reg['previsoes'][0] if reg['previsoes'] else None,
                'slope': reg['slope'],
                'direcao': reg['direcao'],
                'r2': reg['r2'],
                'limite_texto': _formatar_texto_limite_p2(s_p2),
                'nivel_risco': risco['nivel_risco'],
                'badge_classe': risco['badge_classe'],
                'mes_risco': risco['mes_risco'],
                'mensagem': risco['mensagem'],
            })

    serie_p2_sel = series_p2_cache.get(p2_sel) if p2_sel else {}

    series_ef, ef_dbo_prox, radar_ef = _construir_series_eficiencia(
        todos_laudos, mapa_regras, rotulos_futuros, h
    )
    radar_riscos.extend(radar_ef)

    series_rio_cache = {}
    for p_rio in parametros_rio:
        s_rio = _construir_serie_rio(
            p_rio, todos_laudos, impactos_por_laudo, mapa_regras, rotulos_hist, rotulos_futuros, h
        )
        series_rio_cache[p_rio] = s_rio
        reg_r = s_rio['regressao_p4']
        risco_r = s_rio['risco']
        if reg_r['suficiente']:
            radar_riscos.append({
                'escopo': 'Rio Piracicaba (P4)',
                'parametro': p_rio,
                'unidade': s_rio['unidade'],
                'ultimo_valor': reg_r['ultimo_valor'],
                'proximo_previsto': reg_r['previsoes'][0] if reg_r['previsoes'] else None,
                'slope': reg_r['slope'],
                'direcao': reg_r['direcao'],
                'r2': reg_r['r2'],
                'limite_texto': s_rio['limite_classe2_texto'],
                'nivel_risco': risco_r['nivel_risco'],
                'badge_classe': risco_r['badge_classe'],
                'mes_risco': risco_r['mes_risco'],
                'mensagem': risco_r['mensagem'],
            })

    serie_rio_sel = series_rio_cache.get(rio_sel) if rio_sel else {}

    ordem_risco = {'CRÍTICO': 0, 'ATENÇÃO': 1, 'ESTÁVEL': 2, 'MONITORAMENTO': 3, 'INDETERMINADO': 4}
    radar_riscos.sort(key=lambda item: (ordem_risco.get(item['nivel_risco'], 9), item['escopo'], item['parametro']))

    total_criticos = sum(1 for r in radar_riscos if r['nivel_risco'] == 'CRÍTICO')
    total_atencao = sum(1 for r in radar_riscos if r['nivel_risco'] == 'ATENÇÃO')
    regra_dbo = LimiteLegal.buscar_por_nome('DBO5,20', mapa_busca=mapa_regras)
    meta_dbo = regra_dbo.eficiencia_minima_pct if (regra_dbo and regra_dbo.eficiencia_minima_pct is not None) else 60.0

    return {
        'possui_dados': True,
        'possui_tendencia': len(todos_laudos) >= 2,
        'total_campanhas': len(todos_laudos),
        'horizonte': h,
        'rotulos_historico': rotulos_hist,
        'rotulos_futuros': rotulos_futuros,
        'rotulos_todos': rotulos_todos,
        'filtros': {
            'parametros_p2': parametros_p2,
            'parametros_rio': parametros_rio,
            'parametro_p2_selecionado': p2_sel,
            'parametro_rio_selecionado': rio_sel,
            'horizonte': h,
        },
        'kpis': {
            'total_campanhas': len(todos_laudos),
            'horizonte_meses': h,
            'riscos_criticos': total_criticos,
            'riscos_atencao': total_atencao,
            'eficiencia_dbo_prevista': ef_dbo_prox,
            'proximo_mes_label': rotulos_futuros[0] if rotulos_futuros else '--',
            'parametro_p2_direcao': (serie_p2_sel.get('regressao') or {}).get('direcao', '--'),
            'parametro_p2_slope': (serie_p2_sel.get('regressao') or {}).get('slope'),
            'parametro_p2_r2': (serie_p2_sel.get('regressao') or {}).get('r2'),
            'parametro_p2_unidade': serie_p2_sel.get('unidade', ''),
        },
        'serie_p2': serie_p2_sel,
        'eficiencias_ete': {
            'rotulos_historico': rotulos_hist,
            'rotulos_futuros': rotulos_futuros,
            'rotulos_todos': rotulos_todos,
            'meta_dbo': meta_dbo,
            'series': series_ef,
        },
        'serie_rio': serie_rio_sel,
        'radar_riscos': radar_riscos,
    }
