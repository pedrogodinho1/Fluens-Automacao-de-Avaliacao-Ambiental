from collections import OrderedDict
import io
import re
from dataclasses import dataclass, field
from datetime import datetime, date
from types import SimpleNamespace
from flask import abort, render_template
import pandas as pd
import pypdf
from xhtml2pdf import pisa
from app.models import (
    LimiteLegal,
    PontoColeta,
    normalizar_texto,
    sanitizar_float,
)
from app.utils import (
    SessaoStoreLRU,
    gerar_rotulos_campanhas,
    obter_id_sessao,
)


_REGEX_LEITURA_NUMERICA = re.compile(
    r'^\s*([<>])?\s*([+-]?\d+(?:[.,]\d+)*(?:e[+-]?\d+)?)(?:\s*(?:mg/L|u\.?pH|[°º]C|mL/L|UNT|%))?\s*$',
    re.IGNORECASE,
)
_REGEX_MILHAR_VIRGULA = re.compile(r'^[+-]?\d{1,3}(?:,\d{3}){2,}$')
_REGEX_MILHAR_PONTO = re.compile(r'^[+-]?\d{1,3}(?:\.\d{3}){2,}$')
_REGEX_QUEBRAS_CTRL = re.compile(r'[\r\n\t]+')
_REGEX_CHARS_ROTA = re.compile(r'[/\\#?%]+')
_REGEX_ESPACOS_MULT = re.compile(r'\s+')
_REGEX_HIFENS_MULT = re.compile(r'-{2,}')
_REGEX_MES_ISO = re.compile(r'^(\d{4})[-/](\d{2})(?:[-/]\d{2}(?:[T\s]\d{2}:\d{2}:\d{2})?)?$')
_REGEX_MES_BR = re.compile(r'^(\d{2})[-/](\d{4})$')
_REGEX_DATA_BR = re.compile(r'^(\d{2})[-/](\d{2})[-/](\d{4})$')


def converter_numero_br(valor) -> tuple[float | None, str]:
    """
    Converte leituras laboratoriais para float e texto original.
    Suporta formato brasileiro com separador de milhar ('1.200,50', '1.200.000'), decimal com vírgula ('7,2'),
    formato internacional ('1200.5'), notação científica ('2,0e-4') e limites de quantificação ('< 0,01' -> metade do LQ).
    Ignora observações textuais com números misturados (ex.: 'ND - LQ 0,05', 'SMWW 5210').
    """
    if valor is None or isinstance(valor, bool):
        return None, "Sem Dados"
    if isinstance(valor, (int, float)):
        num_direto = sanitizar_float(valor)
        if num_direto is None:
            return None, "Sem Dados"
        return num_direto, str(valor).strip()
    try:
        if pd.isna(valor):
            return None, "Sem Dados"
    except (TypeError, ValueError):
        pass

    val_str = str(valor).strip()
    if not val_str:
        return None, "Sem Dados"

    match_num = _REGEX_LEITURA_NUMERICA.match(val_str)
    if not match_num:
        return None, val_str

    abaixo_lq = match_num.group(1) == '<'
    num_parte = match_num.group(2)

    exp_parte = ''
    idx_exp = num_parte.lower().find('e')
    if idx_exp != -1:
        exp_parte = num_parte[idx_exp:]
        num_parte = num_parte[:idx_exp]

    # Desambigua separador de milhar e decimal nos formatos BR ('1.200,50') e internacional ('1,200.50')
    if ',' in num_parte and '.' in num_parte:
        if num_parte.rfind(',') > num_parte.rfind('.'):
            num_parte = num_parte.replace('.', '').replace(',', '.')
        else:
            num_parte = num_parte.replace(',', '')
    elif ',' in num_parte:
        if num_parte.count(',') >= 2 and _REGEX_MILHAR_VIRGULA.match(num_parte):
            num_parte = num_parte.replace(',', '')
        else:
            num_parte = num_parte.replace(',', '.')
    elif num_parte.count('.') >= 2 and _REGEX_MILHAR_PONTO.match(num_parte):
        num_parte = num_parte.replace('.', '')

    num = sanitizar_float(num_parte + exp_parte)
    if num is None or (abaixo_lq and num < 0):
        return None, val_str
    return (num / 2.0 if abaixo_lq else num), val_str


def sanitizar_codigo_laudo(codigo: str, fallback: str = "LAUDO") -> str:
    """Limpa o código do laudo removendo quebras, separadores de rota e caracteres inseguros para URL."""
    texto = str(codigo or '').strip()
    texto = _REGEX_QUEBRAS_CTRL.sub(' ', texto)
    texto = _REGEX_CHARS_ROTA.sub('-', texto)
    texto = _REGEX_ESPACOS_MULT.sub(' ', texto)
    texto = _REGEX_HIFENS_MULT.sub('-', texto)
    texto = texto.strip(' .-')
    if not texto or texto in ('.', '..'):
        return fallback
    return texto[:80]


@dataclass
class MedicaoSessao:
    """Representa uma medição individual mantida em memória durante a sessão do servidor."""
    codigo_laudo: str
    data_coleta: date
    ponto_coleta: str
    parametro_id: int | None
    parametro: str
    valor_medido: float | None
    valor_texto: str | None
    unidade: str
    status_conformidade: str
    em_conformidade: bool | None
    norma_violada: str | None
    alerta: str | None
    norma_mais_restritiva: str | None = None

    @property
    def limite_ref(self):
        if not self.norma_mais_restritiva:
            return None
        return SimpleNamespace(norma_mais_restritiva=self.norma_mais_restritiva)


@dataclass
class EficienciaSessao:
    """Representa uma taxa de remoção (P1 vs P2) mantida em memória na sessão atual."""
    codigo_laudo: str
    data_referencia: date
    parametro: str
    unidade: str
    entrada_p1: float
    saida_p2: float
    eficiencia_percentual: float
    avaliacao: str
    atingiu_meta: bool | None


@dataclass
class LaudoSessao:
    """
    Agrupa os dados de uma campanha importada em memória sem gravar estado no SQLite.
    Mantém índices derivados pré-calculados para leituras O(1) no Dashboard, Tendências e Parecer.
    """
    codigo_laudo: str
    unidade_monitorada: str
    corpo_receptor: str
    campanha_mes: str
    data_coleta: date
    laboratorio: str
    arquivo_origem: str
    observacoes: str
    medicoes: list = field(default_factory=list)
    eficiencias: list = field(default_factory=list)
    impactos_rio: list | None = None
    medicoes_p2: list = field(default_factory=list, init=False)
    alertas_p2: list = field(default_factory=list, init=False)
    p2_por_parametro: dict = field(default_factory=dict, init=False)
    eficiencia_por_parametro: dict = field(default_factory=dict, init=False)
    impacto_rio_por_parametro: dict = field(default_factory=dict, init=False)
    total_conformes_p2: int = field(default=0, init=False)
    total_nao_conformes_p2: int = field(default=0, init=False)
    total_sem_dados_p2: int = field(default=0, init=False)
    total_informativos_p2: int = field(default=0, init=False)
    total_alertas_rio: int = field(default=0, init=False)
    total_atencao_rio: int = field(default=0, init=False)

    def __post_init__(self):
        medicoes_p2 = []
        alertas_p2 = []
        p2_por_param = {}
        conf = nconf = sem_dados = info = 0
        for m in self.medicoes:
            if m.ponto_coleta == 'P2':
                medicoes_p2.append(m)
                p2_por_param.setdefault(m.parametro, m)
                st = m.status_conformidade
                if st == 'Conforme':
                    conf += 1
                elif st == 'Não Conforme':
                    nconf += 1
                elif st == 'Sem Dados':
                    sem_dados += 1
                else:
                    info += 1
            if m.status_conformidade == 'Não Conforme':
                alertas_p2.append(m)

        self.medicoes_p2 = medicoes_p2
        self.alertas_p2 = alertas_p2
        self.p2_por_parametro = p2_por_param
        self.total_conformes_p2 = conf
        self.total_nao_conformes_p2 = nconf
        self.total_sem_dados_p2 = sem_dados
        self.total_informativos_p2 = info
        self.eficiencia_por_parametro = {e.parametro: e for e in self.eficiencias}

        if self.impactos_rio is None:
            self.impactos_rio = _calcular_impactos_rio_medicoes(self.medicoes)
        self.impacto_rio_por_parametro = {imp['parametro']: imp for imp in self.impactos_rio}
        self.total_alertas_rio = sum(1 for i in self.impactos_rio if i['status_rio'] == 'Alerta de Impacto')
        self.total_atencao_rio = sum(1 for i in self.impactos_rio if i['status_rio'] == 'Atenção')


_MAX_SESSOES_ATIVAS = 100
_MAX_LAUDOS_POR_SESSAO = 100
_TTL_SESSAO_SEGUNDOS = 6 * 3600
_MAX_LINHAS_EXCEL = 50_000
_MAX_PDF_PAGINAS = 100
_MAX_PDF_TEXTO_CHARS = 2_000_000

_SESSOES_STORE = SessaoStoreLRU(
    fabrica_estado=OrderedDict,
    max_sessoes=_MAX_SESSOES_ATIVAS,
    ttl_segundos=_TTL_SESSAO_SEGUNDOS,
)
_SESSOES_LOCK = _SESSOES_STORE.lock
_HOOKS_ALTERACAO_LAUDOS = []


def registrar_hook_alteracao_laudos(callback) -> None:
    """Registra callback notificado quando laudos da sessão são salvos, excluídos ou limpos."""
    if callback not in _HOOKS_ALTERACAO_LAUDOS:
        _HOOKS_ALTERACAO_LAUDOS.append(callback)


def _notificar_alteracao_laudos(codigos: list[str] | None = None) -> None:
    """Notifica caches dependentes (como o parecer narrativo de IA) para evitar dados obsoletos."""
    for hook in list(_HOOKS_ALTERACAO_LAUDOS):
        try:
            hook(codigos)
        except Exception:
            pass


def _obter_id_sessao(criar: bool = True) -> str | None:
    """Alias interno para obter_id_sessao, mantendo compatibilidade com chamadas legadas."""
    return obter_id_sessao(criar=criar)


def _obter_armazenamento_sessao(criar: bool = False) -> OrderedDict[str, LaudoSessao] | None:
    """Retorna o mapa de laudos isolado da sessão atual com expiração por TTL e limite LRU."""
    return _SESSOES_STORE.obter(criar=criar)


def _salvar_laudos_sessao(novos_laudos: dict[str, LaudoSessao]) -> None:
    """Grava ou atualiza laudos na sessão atual de forma thread-safe e invalida caches dependentes."""
    with _SESSOES_LOCK:
        store = _obter_armazenamento_sessao(criar=True)
        for codigo, laudo in novos_laudos.items():
            store[codigo] = laudo
            store.move_to_end(codigo)
        while len(store) > _MAX_LAUDOS_POR_SESSAO:
            store.popitem(last=False)
    _notificar_alteracao_laudos(list(novos_laudos.keys()))


def listar_laudos_sessao(ordem_desc: bool = True) -> list:
    """Retorna as campanhas importadas na sessão atual ordenadas por data de coleta."""
    with _SESSOES_LOCK:
        store = _obter_armazenamento_sessao(criar=False)
        if not store:
            return []
        laudos = list(store.values())
    return sorted(
        laudos,
        key=lambda l: (l.data_coleta, l.campanha_mes, l.codigo_laudo),
        reverse=ordem_desc,
    )

# Sinônimos para identificar nomes de colunas comuns em planilhas laboratoriais
MAPA_COLUNAS_EXCEL = {
    'id_laudo': 'id_laudo',
    'codigo_laudo': 'id_laudo',
    'laudo': 'id_laudo',
    'numero_laudo': 'id_laudo',
    'data_coleta': 'data_coleta',
    'data': 'data_coleta',
    'data_amostragem': 'data_coleta',
    'mes_referencia': 'mes_referencia',
    'campanha': 'mes_referencia',
    'mes': 'mes_referencia',
    'mes_ano': 'mes_referencia',
    'codigo_ponto': 'codigo_ponto',
    'ponto': 'codigo_ponto',
    'cod_ponto': 'codigo_ponto',
    'ponto_coleta': 'ponto_coleta',
    'ponto_amostragem': 'ponto_coleta',
    'parametro': 'parametro',
    'ensaio': 'parametro',
    'analise': 'parametro',
    'unidade': 'unidade',
    'unid': 'unidade',
    'unidade_medida': 'unidade',
    'resultado': 'resultado',
    'valor': 'resultado',
    'valor_medido': 'resultado',
    'concentracao': 'resultado',
    'metodo_analise': 'metodo_analise',
    'metodo': 'metodo_analise',
    'lq_metodo': 'lq_metodo',
    'lq': 'lq_metodo',
}


_ABAS_METADADOS_NORM = {
    'metadados_amostras',
    'metadados',
    'informacoes',
    'configuracao',
    'cadastro',
}


def extrair_metadados_planilha(excel_file: pd.ExcelFile) -> dict:
    """
    Busca abas auxiliares de metadados na planilha (ex.: Metadados_Amostras) para
    preencher laboratório, unidade monitorada e corpo receptor automaticamente.
    """
    metadados = {
        'laboratorio': 'Laboratório Acreditado',
        'unidade_monitorada': 'ETE Industrial',
        'corpo_receptor': 'Rio Piracicaba (Classe 2)',
        'observacoes': 'Importação de dados laboratoriais via pandas.'
    }

    aba_meta = next(
        (s for s in excel_file.sheet_names if normalizar_texto(s).replace(' ', '_') in _ABAS_METADADOS_NORM),
        None,
    )

    if aba_meta:
        try:
            df_meta = pd.read_excel(excel_file, sheet_name=aba_meta, header=None)
            if df_meta.shape[1] >= 2:
                for _, row in df_meta.iterrows():
                    val_bruto = row.iloc[1]
                    if pd.isna(val_bruto):
                        continue
                    chave = normalizar_texto(row.iloc[0])
                    valor = str(val_bruto).strip()
                    if valor and valor.lower() not in ('nan', 'none', 'valor'):
                        if 'laborat' in chave:
                            metadados['laboratorio'] = valor
                        elif 'unidade' in chave:
                            metadados['unidade_monitorada'] = valor
                        elif 'receptor' in chave or 'rio' in chave:
                            metadados['corpo_receptor'] = valor
                        elif 'observa' in chave:
                            metadados['observacoes'] = valor
        except Exception:
            pass

    return metadados


def _aba_tem_colunas_obrigatorias(excel_file: pd.ExcelFile, nome_aba: str) -> bool:
    """Verifica se a aba possui ao menos as colunas canônicas 'parametro' e 'resultado' lendo só a 1ª linha."""
    try:
        cols = None
        book = getattr(excel_file, 'book', None)
        if book is not None and hasattr(book, '__getitem__'):
            ws = book[nome_aba]
            if hasattr(ws, 'iter_rows'):
                primeira_linha = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), None)
                if primeira_linha is not None:
                    cols = [c for c in primeira_linha if c is not None]
        if cols is None:
            cols = pd.read_excel(excel_file, sheet_name=nome_aba, nrows=0).columns
        cols_canonicas = {
            MAPA_COLUNAS_EXCEL.get(normalizar_texto(str(c)).replace(' ', '_'), '')
            for c in cols
        }
        return {'parametro', 'resultado'}.issubset(cols_canonicas)
    except Exception:
        return False


def selecionar_aba_dados(excel_file: pd.ExcelFile) -> str:
    """Seleciona a aba principal de medições ignorando abas de metadados e validando cabeçalhos."""
    abas = excel_file.sheet_names
    preferenciais = ['dados_importacao', 'dados', 'medicoes', 'resultados', 'laudo', 'planilha1']
    for p in preferenciais:
        for aba in abas:
            if normalizar_texto(aba).replace(' ', '_') == p and _aba_tem_colunas_obrigatorias(excel_file, aba):
                return aba

    candidatas = [
        aba for aba in abas
        if normalizar_texto(aba).replace(' ', '_') not in _ABAS_METADADOS_NORM
    ]
    for aba in candidatas:
        if _aba_tem_colunas_obrigatorias(excel_file, aba):
            return aba

    for p in preferenciais:
        for aba in abas:
            if normalizar_texto(aba).replace(' ', '_') == p:
                return aba

    return candidatas[0] if candidatas else abas[0]


def _parsear_datas_excel(serie: pd.Series) -> pd.Series:
    """Converte datas de planilhas priorizando ISO (YYYY-MM-DD) antes de DD/MM/YYYY sem inverter dia e mês."""
    formatos_ordenados = (
        '%Y-%m-%d',
        '%Y-%m-%d %H:%M:%S',
        '%Y-%m-%dT%H:%M:%S',
        '%d/%m/%Y',
        '%d/%m/%Y %H:%M:%S',
        '%d-%m-%Y',
        '%Y/%m/%d',
    )

    def _converter_item(v):
        if v is None or isinstance(v, bool):
            return pd.NaT
        try:
            if pd.isna(v):
                return pd.NaT
        except (TypeError, ValueError):
            pass
        if isinstance(v, pd.Timestamp):
            return v.normalize()
        if isinstance(v, datetime):
            return pd.Timestamp(v.date())
        if isinstance(v, date):
            return pd.Timestamp(v)
        s = str(v).strip()
        if not s or s.lower() in ('nan', 'none', 'nat'):
            return pd.NaT
        for fmt in formatos_ordenados:
            try:
                return pd.Timestamp(datetime.strptime(s, fmt).date())
            except ValueError:
                continue
        dt = pd.to_datetime(s, errors='coerce', dayfirst=True)
        return dt.normalize() if pd.notna(dt) else pd.NaT

    return pd.to_datetime(serie.map(_converter_item), errors='coerce')


def padronizar_dataframe_pandas(df: pd.DataFrame) -> pd.DataFrame:
    """
    Normaliza os nomes das colunas via dicionário de sinônimos, consolida colunas duplicadas,
    remove linhas sem parâmetro e resolve datas, mês de referência e pontos P1 a P4.
    """
    df = df.dropna(how='all').copy()
    if len(df) > _MAX_LINHAS_EXCEL:
        raise ValueError(
            f"A planilha excede o limite máximo de {_MAX_LINHAS_EXCEL:,} linhas por importação.".replace(',', '.')
        )

    # Consolida colunas que mapeiam para o mesmo nome canônico (priorizando o nome exato)
    colunas_consolidadas = {}
    prioridade_exata = {}
    for idx, col in enumerate(df.columns):
        col_limpa = normalizar_texto(str(col)).replace(' ', '_')
        alvo = MAPA_COLUNAS_EXCEL.get(col_limpa, col_limpa) or f"col_{idx}"
        serie = df.iloc[:, idx]
        eh_exata = col_limpa == alvo
        if alvo not in colunas_consolidadas:
            colunas_consolidadas[alvo] = serie
            prioridade_exata[alvo] = eh_exata
        elif eh_exata and not prioridade_exata[alvo]:
            colunas_consolidadas[alvo] = serie.combine_first(colunas_consolidadas[alvo])
            prioridade_exata[alvo] = True
        else:
            colunas_consolidadas[alvo] = colunas_consolidadas[alvo].combine_first(serie)

    df = pd.DataFrame(colunas_consolidadas)

    for obrigatoria in ['parametro', 'resultado']:
        if obrigatoria not in df.columns:
            raise ValueError(f"A planilha precisa ter a coluna '{obrigatoria}'.")

    # Remove linhas de rodapé ou observação onde a coluna de parâmetro está vazia
    param_limpo = df['parametro'].map(lambda v: str(v).strip() if pd.notna(v) else '')
    df = df[param_limpo.ne('') & param_limpo.str.lower().ne('nan')].copy()

    if df.empty:
        raise ValueError("A planilha não possui linhas de medições preenchidas.")

    df['parametro'] = df['parametro'].map(lambda v: str(v).strip())

    if 'data_coleta' in df.columns:
        df['data_coleta'] = _parsear_datas_excel(df['data_coleta'])
    else:
        df['data_coleta'] = pd.to_datetime(datetime.now().date())

    mes_fallback = df['data_coleta'].dt.strftime('%Y-%m').fillna(date.today().strftime('%Y-%m'))
    if 'mes_referencia' not in df.columns or df['mes_referencia'].isna().all():
        df['mes_referencia'] = mes_fallback
    else:
        def _formatar_mes_ref(v):
            if v is None or pd.isna(v):
                return None
            if isinstance(v, (datetime, date, pd.Timestamp)):
                return v.strftime('%Y-%m')
            s = str(v).strip()
            if not s or s.lower() in ('nan', 'none', 'nat'):
                return None
            m_iso = _REGEX_MES_ISO.match(s)
            if m_iso and 1 <= int(m_iso.group(2)) <= 12:
                return f"{m_iso.group(1)}-{m_iso.group(2)}"
            m_br_mes = _REGEX_MES_BR.match(s)
            if m_br_mes and 1 <= int(m_br_mes.group(1)) <= 12:
                return f"{m_br_mes.group(2)}-{m_br_mes.group(1)}"
            m_br_data = _REGEX_DATA_BR.match(s)
            if m_br_data and 1 <= int(m_br_data.group(2)) <= 12:
                return f"{m_br_data.group(3)}-{m_br_data.group(2)}"
            return s

        mes_limpo = df['mes_referencia'].map(_formatar_mes_ref)
        df['mes_referencia'] = mes_limpo.fillna(mes_fallback).astype(str).str.strip()

    # Resolve P1 a P4 usando tanto códigos diretos quanto sinônimos cadastrados em pontos_coleta
    mapa_pontos = PontoColeta.montar_mapa_sinonimos()
    if 'codigo_ponto' in df.columns or 'ponto_coleta' in df.columns:
        serie_ponto = (
            df['codigo_ponto'].combine_first(df['ponto_coleta'])
            if ('codigo_ponto' in df.columns and 'ponto_coleta' in df.columns)
            else (df['codigo_ponto'] if 'codigo_ponto' in df.columns else df['ponto_coleta'])
        )
        df['codigo_ponto'] = serie_ponto.map(
            lambda v: PontoColeta.resolver_codigo(v, mapa_sinonimos=mapa_pontos) or ''
        )
        df = df[df['codigo_ponto'].ne('')].copy()
        if df.empty:
            raise ValueError("Nenhum ponto de coleta válido (P1 a P4) foi identificado na planilha.")
    else:
        df['codigo_ponto'] = 'P2'

    if 'unidade' not in df.columns:
        df['unidade'] = ''
    else:
        df['unidade'] = df['unidade'].map(
            lambda v: '' if (pd.isna(v) or str(v).strip().lower() in ('', 'nan', 'none')) else str(v).strip()
        )

    return df


def _calcular_eficiencias_linhas(
    linhas_mes: list[tuple],
    codigo_laudo: str,
    data_ref: date,
    mapa_regras: dict,
) -> tuple[list, list]:
    """Calcula eficiências P1 vs P2 diretamente sobre tuplas pré-extraídas sem overhead de DataFrame."""
    p1_map = {}
    p2_map = {}
    for param_norm, ponto, val_num, nome_param, unidade in linhas_mes:
        if ponto == 'P1' and param_norm not in p1_map:
            p1_map[param_norm] = (val_num, nome_param, unidade)
        elif ponto == 'P2' and param_norm not in p2_map:
            p2_map[param_norm] = val_num

    eficiencias_dicts = []
    eficiencias_objs = []
    for param_norm in sorted(p1_map.keys() & p2_map.keys()):
        v1, nome_param, unidade_raw = p1_map[param_norm]
        v2 = p2_map[param_norm]
        if v1 is None or v2 is None or v1 <= 0 or v2 < 0:
            continue
        regra_param = LimiteLegal.buscar_por_nome(nome_param, mapa_busca=mapa_regras)
        # Só calcula remoção para parâmetros de carga (DBO, DQO, SST), não para pH ou temperatura
        if not regra_param or not regra_param.calcula_eficiencia:
            continue

        unidade = unidade_raw or regra_param.unidade or 'mg/L'
        avaliacao_ef = regra_param.avaliar_eficiencia(v1, v2)
        if avaliacao_ef['eficiencia_pct'] is None:
            continue

        ef_obj = EficienciaSessao(
            codigo_laudo=codigo_laudo,
            data_referencia=data_ref,
            parametro=regra_param.parametro,
            unidade=unidade,
            entrada_p1=v1,
            saida_p2=v2,
            eficiencia_percentual=avaliacao_ef['eficiencia_pct'],
            avaliacao=avaliacao_ef['avaliacao'],
            atingiu_meta=avaliacao_ef['atingiu_meta'],
        )
        eficiencias_objs.append(ef_obj)
        eficiencias_dicts.append({
            'parametro': ef_obj.parametro,
            'entrada_p1': v1,
            'saida_p2': v2,
            'unidade': unidade,
            'eficiencia_pct': avaliacao_ef['eficiencia_pct'],
            'avaliacao': avaliacao_ef['avaliacao'],
            'atingiu_meta': avaliacao_ef['atingiu_meta'],
        })

    return eficiencias_dicts, eficiencias_objs


def calcular_eficiencias_campanha(
    df_mes: pd.DataFrame,
    codigo_laudo: str,
    data_ref: date,
    mapa_regras: dict = None,
) -> tuple:
    """
    Calcula a eficiência ((P1 - P2) / P1) * 100 para parâmetros que tenham
    medição tanto no bruto quanto no tratado naquele mês.
    """
    mapa = mapa_regras if mapa_regras is not None else LimiteLegal.montar_mapa_busca()
    linhas_mes = [
        (p_norm, str(pt).strip().upper(), sanitizar_float(val), str(nome), str(unid).strip())
        for p_norm, pt, val, nome, unid in zip(
            df_mes['parametro_normalizado'].tolist(),
            df_mes['codigo_ponto'].tolist(),
            df_mes['resultado_num'].tolist(),
            df_mes['parametro'].tolist(),
            df_mes['unidade'].tolist(),
        )
    ]
    return _calcular_eficiencias_linhas(linhas_mes, codigo_laudo, data_ref, mapa)


def classificar_impacto_rio(regra, nome_param: str, v3: float, v4: float, unidade: str, v2: float = None) -> dict:
    """
    Avalia o impacto ambiental no Rio Piracicaba comparando Montante (P3) e Jusante (P4).
    Verifica limites máximos e mínimos do CONAMA 357/2005 (Classe 2), variação térmica
    de 3 °C e elevações >= 20% (ou aporte com P3 = 0) atribuíveis ao lançamento da ETE.
    """
    v3_val = sanitizar_float(v3)
    v4_val = sanitizar_float(v4)
    v2_val = sanitizar_float(v2)

    param_oficial = regra.parametro if regra else nome_param
    param_norm = normalizar_texto(param_oficial)
    negativo_invalido = (
        param_norm != 'temperatura'
        and ((v3_val is not None and v3_val < 0) or (v4_val is not None and v4_val < 0))
    )
    if v3_val is None or v4_val is None or negativo_invalido:
        return {
            'parametro': param_oficial,
            'montante_p3': v3_val,
            'jusante_p4': v4_val,
            'diferenca': None,
            'variacao_pct': None,
            'unidade': unidade,
            'status_rio': 'Sem Dados',
            'alerta_impacto': None,
            'limite_classe2': regra.texto_conama357 if regra else 'Não tabelado',
            'limite_max_classe2': regra.limite_max_conama357 if regra else None,
            'limite_min_classe2': regra.limite_min_conama357 if regra else None,
        }

    delta = round(v4_val - v3_val, 6)
    if v3_val > 0:
        var_pct = round(((v4_val - v3_val) / v3_val) * 100.0, 1)
    elif v3_val == 0 and v4_val == 0:
        var_pct = 0.0
    else:
        var_pct = None

    var_txt = f" ({var_pct:+.1f}%)" if var_pct is not None else " (ausente à montante)"

    status_rio = "Normal"
    alerta_impacto = None

    if regra and regra.limite_max_conama357 is not None and v4_val > regra.limite_max_conama357:
        status_rio = "Alerta de Impacto"
        alerta_impacto = (
            f"Concentração em Jusante (P4 = {v4_val} {unidade}) ultrapassou o limite "
            f"do CONAMA 357/2005 Classe 2 (<= {regra.limite_max_conama357} {unidade}). "
            f"Variação de {delta:+g} {unidade}{var_txt} em relação a Montante (P3 = {v3_val} {unidade})."
        )
    elif regra and regra.limite_min_conama357 is not None and v4_val < regra.limite_min_conama357:
        status_rio = "Alerta de Impacto"
        alerta_impacto = (
            f"Valor em Jusante (P4 = {v4_val} {unidade}) ficou abaixo do mínimo "
            f"exigido pelo CONAMA 357/2005 Classe 2 (>= {regra.limite_min_conama357} {unidade}). "
            f"Variação de {delta:+g} {unidade}{var_txt} em relação a Montante (P3 = {v3_val} {unidade})."
        )
    elif param_norm == 'temperatura' and abs(delta) >= 3.0:
        status_rio = "Alerta de Impacto"
        alerta_impacto = (
            f"Variação térmica de {delta:+.1f} {unidade} entre Montante (P3 = {v3_val} {unidade}) "
            f"e Jusante (P4 = {v4_val} {unidade}) atingiu ou superou o limite de 3,0 °C na zona de mistura."
        )
    elif delta > 0 and (var_pct is None or var_pct >= 20.0) and 'oxigenio dissolvido' not in param_norm:
        status_rio = "Atenção"
        prefixo_elev = (
            f"Elevação de {var_pct:+.1f}% no rio após o lançamento"
            if var_pct is not None
            else "Aporte detectado no rio após o lançamento"
        )
        if v2_val is not None:
            alerta_impacto = (
                f"{prefixo_elev} (P3 = {v3_val} -> P4 = {v4_val} {unidade}). "
                f"Concentração no Tratado (P2 = {v2_val} {unidade}). "
                f"Recomenda-se investigar a contribuição da ETE."
            )
        else:
            alerta_impacto = (
                f"{prefixo_elev} (P3 = {v3_val} -> P4 = {v4_val} {unidade}). "
                f"Recomenda-se investigar a contribuição da ETE."
            )

    return {
        'parametro': param_oficial,
        'montante_p3': v3_val,
        'jusante_p4': v4_val,
        'diferenca': delta,
        'variacao_pct': var_pct,
        'unidade': unidade,
        'status_rio': status_rio,
        'alerta_impacto': alerta_impacto,
        'limite_classe2': regra.texto_conama357 if regra else 'Não tabelado',
        'limite_max_classe2': regra.limite_max_conama357 if regra else None,
        'limite_min_classe2': regra.limite_min_conama357 if regra else None,
    }


def _avaliar_impacto_rio_linhas(linhas_mes: list[tuple], mapa_regras: dict) -> list:
    """Compara P3 vs P4 diretamente sobre tuplas pré-extraídas sem indexação custosa de DataFrame."""
    p2_map = {}
    p3_map = {}
    p4_map = {}
    for param_norm, ponto, val_num, nome_param, unidade in linhas_mes:
        if ponto == 'P3' and param_norm not in p3_map:
            p3_map[param_norm] = (val_num, nome_param, unidade)
        elif ponto == 'P4' and param_norm not in p4_map:
            p4_map[param_norm] = (val_num, unidade)
        elif ponto == 'P2' and param_norm not in p2_map:
            p2_map[param_norm] = val_num

    impactos = []
    for param_norm in sorted(p3_map.keys() & p4_map.keys()):
        v3, nome_param, unidade_p3 = p3_map[param_norm]
        v4, unidade_p4 = p4_map[param_norm]
        if v3 is None or v4 is None:
            continue
        v2 = p2_map.get(param_norm)
        regra = LimiteLegal.buscar_por_nome(nome_param, mapa_busca=mapa_regras)
        unidade = unidade_p4 or unidade_p3 or (regra.unidade if regra else 'mg/L')
        impactos.append(classificar_impacto_rio(regra, nome_param, v3, v4, unidade, v2=v2))

    return impactos


def avaliar_impacto_corpo_receptor(df_mes: pd.DataFrame, mapa_regras: dict = None) -> list:
    """
    Compara as concentrações entre Montante (P3) e Jusante (P4) no rio.
    Se P4 ultrapassar os limites do CONAMA 357 (Classe 2) ou subir de forma
    expressiva após o efluente tratado, gera um aviso de investigação.
    """
    mapa = mapa_regras if mapa_regras is not None else LimiteLegal.montar_mapa_busca()
    linhas_mes = [
        (p_norm, str(pt).strip().upper(), sanitizar_float(val), str(nome), str(unid).strip())
        for p_norm, pt, val, nome, unid in zip(
            df_mes['parametro_normalizado'].tolist(),
            df_mes['codigo_ponto'].tolist(),
            df_mes['resultado_num'].tolist(),
            df_mes['parametro'].tolist(),
            df_mes['unidade'].tolist(),
        )
    ]
    return _avaliar_impacto_rio_linhas(linhas_mes, mapa)


def _garantir_codigo_unico(codigo_candidato: str, sufixo: str, existentes: dict) -> str:
    """Garante código único respeitando o limite de 80 caracteres mesmo em caso de truncamento."""
    codigo = sanitizar_codigo_laudo(codigo_candidato, fallback=sanitizar_codigo_laudo(sufixo, fallback="CAMP-SESSAO"))
    if codigo not in existentes:
        return codigo

    suf_limpo = sanitizar_codigo_laudo(sufixo, fallback="2")
    max_base = max(1, 80 - len(suf_limpo) - 1)
    candidato = sanitizar_codigo_laudo(f"{codigo[:max_base]}-{suf_limpo}", fallback=f"CAMP-{len(existentes) + 1}")
    contador = 2
    while candidato in existentes:
        extra = f"-{contador}"
        candidato = sanitizar_codigo_laudo(f"{codigo[:max(1, 80 - len(extra))]}{extra}", fallback=f"CAMP-{len(existentes) + contador}")
        contador += 1
    return candidato


def importar_relatorio_excel(origem_arquivo, nome_arquivo: str = "relatorio.xlsx") -> dict:
    """
    Lê a planilha Excel via pandas, valida as regras ambientais e salva na sessão em memória.
    Aceita tanto caminho de arquivo em disco quanto o buffer vindo do upload HTTP.
    """
    try:
        with pd.ExcelFile(origem_arquivo, engine='openpyxl') as excel_file:
            metadados = extrair_metadados_planilha(excel_file)
            nome_aba = selecionar_aba_dados(excel_file)
            df_bruto = pd.read_excel(excel_file, sheet_name=nome_aba)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("A planilha .xlsx está corrompida ou em um formato incompatível.") from exc

    df = padronizar_dataframe_pandas(df_bruto)

    # Pré-carrega o mapa de limites legais uma única vez em cache (evita consultas ao SQLite)
    mapa_regras = LimiteLegal.montar_mapa_busca()
    cache_regras = {}

    def _buscar_regra_cache(nome_bruto: str):
        norm = normalizar_texto(nome_bruto)
        if norm not in cache_regras:
            cache_regras[norm] = LimiteLegal.buscar_por_nome(nome_bruto, mapa_busca=mapa_regras)
        return cache_regras[norm]

    # Agrupa todas as linhas por mês em passagem única de listas Python (elimina iterrows e filtros O(M*N))
    meses_col = df['mes_referencia'].tolist()
    params_col = df['parametro'].tolist()
    pontos_col = df['codigo_ponto'].tolist()
    unidades_col = df['unidade'].tolist()
    resultados_col = df['resultado'].tolist()
    datas_col = df['data_coleta'].tolist()
    ids_col = df['id_laudo'].tolist() if 'id_laudo' in df.columns else [None] * len(df)

    linhas_por_mes: dict[str, list[tuple]] = {}
    data_por_mes: dict[str, date] = {}
    codigos_brutos_por_mes: dict[str, str | None] = {}

    for mes, nome_raw, ponto_raw, unid_raw, res_raw, dt_val, id_raw in zip(
        meses_col, params_col, pontos_col, unidades_col, resultados_col, datas_col, ids_col
    ):
        nome_param = str(nome_raw).strip()
        ponto = str(ponto_raw).strip().upper()
        unid = str(unid_raw).strip()
        regra_param = _buscar_regra_cache(nome_param)
        param_norm = regra_param.parametro_norm if regra_param else normalizar_texto(nome_param)
        val_num, val_txt = converter_numero_br(res_raw)

        linhas_por_mes.setdefault(mes, []).append(
            (param_norm, ponto, val_num, val_txt, nome_param, unid, regra_param)
        )
        if mes not in data_por_mes and pd.notna(dt_val):
            data_por_mes[mes] = dt_val.date() if hasattr(dt_val, 'date') else dt_val
        if mes not in codigos_brutos_por_mes and id_raw is not None and pd.notna(id_raw):
            id_txt = str(id_raw).strip()
            if id_txt and id_txt.lower() not in ('nan', 'none'):
                cod_limpo = sanitizar_codigo_laudo(id_txt, fallback='')
                if cod_limpo:
                    codigos_brutos_por_mes[mes] = cod_limpo

    resultado_processamento = {
        'sucesso': True,
        'formato': 'excel',
        'arquivo': nome_arquivo,
        'aba_lida': nome_aba,
        'total_linhas': len(df),
        'campanhas_processadas': [],
        'total_alertas': 0,
        'alertas': [],
        'eficiencias': [],
        'impactos_rio': [],
        'medicoes_p2': [],
        'relatorios_por_mes': {}
    }

    novos_laudos = {}
    meses_ordenados = sorted(linhas_por_mes.keys())

    # Evita colisão quando a mesma planilha multi-mês repete o mesmo id_laudo em meses diferentes
    contagem_codigos = {}
    for mes in meses_ordenados:
        cod = codigos_brutos_por_mes.get(mes)
        if cod:
            contagem_codigos[cod] = contagem_codigos.get(cod, 0) + 1

    for mes in meses_ordenados:
        linhas_mes_completas = linhas_por_mes[mes]
        data_coleta_mes = data_por_mes.get(mes) or date.today()
        codigo_base = codigos_brutos_por_mes.get(mes)
        if codigo_base and contagem_codigos.get(codigo_base, 0) > 1:
            suf_mes = sanitizar_codigo_laudo(mes, fallback='M')
            max_base = max(1, 80 - len(suf_mes) - 1)
            codigo_candidato = f"{codigo_base[:max_base]}-{suf_mes}"
        elif codigo_base:
            codigo_candidato = codigo_base
        else:
            codigo_candidato = f"CAMP-{mes}"
        codigo_campanha = _garantir_codigo_unico(codigo_candidato, mes, novos_laudos)

        linhas_simples = [
            (p_norm, ponto, val_num, nome_param, unid)
            for p_norm, ponto, val_num, _val_txt, nome_param, unid, _regra in linhas_mes_completas
        ]
        eficiencias_mes, eficiencias_objs = _calcular_eficiencias_linhas(
            linhas_simples, codigo_campanha, data_coleta_mes, mapa_regras
        )
        eficiencias_map = {e['parametro']: e['eficiencia_pct'] for e in eficiencias_mes}

        medicoes_mes = []
        alertas_mes = []

        for _p_norm, ponto, val_num, val_txt, nome_param, unid_raw, regra_param in linhas_mes_completas:
            unidade = unid_raw or (regra_param.unidade if regra_param else 'mg/L')
            status_conf = "Informativo"
            em_conf = None
            norma_violada = None
            alerta_texto = None

            # Avalia limites no Efluente Tratado (P2), incluindo eficiência de remoção quando aplicável
            if ponto == 'P2' and regra_param:
                ef_param = eficiencias_map.get(regra_param.parametro)
                avaliacao = regra_param.avaliar_p2(val_num, eficiencia_pct=ef_param)
                status_conf = avaliacao['status_conformidade']
                em_conf = avaliacao['em_conformidade']
                norma_violada = avaliacao['norma_violada']
                alerta_texto = avaliacao['alerta']

                if status_conf == "Não Conforme":
                    alertas_mes.append({
                        'mes': mes,
                        'ponto': ponto,
                        'parametro': regra_param.parametro,
                        'valor': val_num,
                        'unidade': unidade,
                        'norma_violada': norma_violada,
                        'mensagem': alerta_texto
                    })

            medicao = MedicaoSessao(
                codigo_laudo=codigo_campanha,
                data_coleta=data_coleta_mes,
                ponto_coleta=ponto,
                parametro_id=regra_param.id if regra_param else None,
                parametro=regra_param.parametro if regra_param else nome_param,
                valor_medido=val_num,
                valor_texto=val_txt,
                unidade=unidade,
                status_conformidade=status_conf,
                em_conformidade=em_conf,
                norma_violada=norma_violada,
                alerta=alerta_texto,
                norma_mais_restritiva=regra_param.norma_mais_restritiva if regra_param else None,
            )
            medicoes_mes.append(medicao)
            if ponto == 'P2':
                resultado_processamento['medicoes_p2'].append({
                    'mes': mes,
                    'parametro': medicao.parametro,
                    'valor_medido': medicao.valor_medido,
                    'valor_texto': medicao.valor_texto,
                    'unidade': medicao.unidade,
                    'norma_mais_restritiva': medicao.norma_mais_restritiva or 'Monitoramento',
                    'status_conformidade': medicao.status_conformidade,
                })

        impactos_rio_mes = _avaliar_impacto_rio_linhas(linhas_simples, mapa_regras)

        novos_laudos[codigo_campanha] = LaudoSessao(
            codigo_laudo=codigo_campanha,
            unidade_monitorada=metadados['unidade_monitorada'][:150],
            corpo_receptor=metadados['corpo_receptor'][:150],
            campanha_mes=str(mes).strip()[:32],
            data_coleta=data_coleta_mes,
            laboratorio=metadados['laboratorio'][:150],
            arquivo_origem=str(nome_arquivo)[:255],
            observacoes=metadados['observacoes'][:500],
            medicoes=medicoes_mes,
            eficiencias=eficiencias_objs,
            impactos_rio=impactos_rio_mes,
        )

        resultado_processamento['campanhas_processadas'].append(mes)
        resultado_processamento['total_alertas'] += len(alertas_mes)
        resultado_processamento['alertas'].extend(alertas_mes)
        resultado_processamento['eficiencias'].extend([{**e, 'mes': mes} for e in eficiencias_mes])
        resultado_processamento['impactos_rio'].extend([{**i, 'mes': mes} for i in impactos_rio_mes])

        resultado_processamento['relatorios_por_mes'][mes] = {
            'codigo_laudo': codigo_campanha,
            'data_coleta': data_coleta_mes.strftime('%d/%m/%Y'),
            'total_medicoes': len(medicoes_mes),
            'alertas': alertas_mes,
            'eficiencias': eficiencias_mes,
            'impactos_rio': impactos_rio_mes
        }

    _salvar_laudos_sessao(novos_laudos)
    return resultado_processamento


def _mapear_primeira_medicao(medicoes: list) -> dict:
    """Mapeia cada parâmetro mantendo sempre a primeira medição (alinhado ao iloc[0] da importação)."""
    mapa = {}
    for m in medicoes:
        mapa.setdefault(m.parametro, m)
    return mapa


def _calcular_impactos_rio_medicoes(medicoes: list, mapa_regras: dict = None) -> list:
    """Monta o comparativo de qualidade do Rio Piracicaba (P3 vs P4) a partir das medições de um laudo."""
    mapa = mapa_regras if mapa_regras is not None else LimiteLegal.montar_mapa_busca()
    p2_map = _mapear_primeira_medicao([m for m in medicoes if m.ponto_coleta == 'P2'])
    p3_map = _mapear_primeira_medicao([m for m in medicoes if m.ponto_coleta == 'P3'])
    p4_map = _mapear_primeira_medicao([m for m in medicoes if m.ponto_coleta == 'P4'])

    impactos = []
    for param_nome in sorted(set(p3_map.keys()).intersection(set(p4_map.keys()))):
        m3 = p3_map[param_nome]
        m4 = p4_map[param_nome]
        v3 = sanitizar_float(m3.valor_medido)
        v4 = sanitizar_float(m4.valor_medido)
        if v3 is None or v4 is None:
            continue
        v2 = sanitizar_float(p2_map[param_nome].valor_medido) if param_nome in p2_map else None
        regra = LimiteLegal.buscar_por_nome(param_nome, mapa_busca=mapa)
        unidade = m4.unidade or m3.unidade or (regra.unidade if regra else 'mg/L')
        impactos.append(classificar_impacto_rio(regra, param_nome, v3, v4, unidade, v2=v2))
    return impactos


_MAX_PDFS_CACHE_SESSAO = 15
_CACHE_PDF_STORE = SessaoStoreLRU(
    fabrica_estado=OrderedDict,
    max_sessoes=_MAX_SESSOES_ATIVAS,
    ttl_segundos=_TTL_SESSAO_SEGUNDOS,
)


def invalidar_cache_pdf(codigos: list[str] | None = None) -> None:
    """Invalida os PDFs em cache da sessão atual quando laudos são alterados, excluídos ou limpos."""
    with _CACHE_PDF_STORE.lock:
        mapa = _CACHE_PDF_STORE.obter(criar=False)
        if not mapa:
            return
        if codigos is None:
            mapa.clear()
            return
        for cod in codigos:
            mapa.pop(cod, None)


registrar_hook_alteracao_laudos(invalidar_cache_pdf)


def obter_contexto_relatorio(codigo_laudo: str) -> dict:
    """
    Recupera os dados completos de uma campanha carregada na sessão atual.
    Reaproveitado tanto para a tela HTML quanto para a geração do relatório em PDF.
    """
    with _SESSOES_LOCK:
        store = _obter_armazenamento_sessao(criar=False)
        laudo = store.get(codigo_laudo) if store else None
    if not laudo:
        abort(404)

    return {
        'laudo': laudo,
        'medicoes_p2': laudo.medicoes_p2,
        'eficiencias': laudo.eficiencias,
        'alertas': laudo.alertas_p2,
        'impactos_rio': laudo.impactos_rio,
        'data_emissao': datetime.now().strftime('%d/%m/%Y às %H:%M')
    }


def _link_callback_pdf_seguro(_uri, _rel):
    """Bloqueia busca de recursos externos ou arquivos locais durante a renderização PDF (anti-SSRF/LFI)."""
    return ''


def gerar_pdf_relatorio(dados_contexto: dict, usar_cache: bool = True) -> io.BytesIO:
    """
    Renderiza o template HTML dedicado (relatorio_pdf.html) e converte em PDF usando xhtml2pdf.
    Mantém cache em memória por sessão (invalidado em qualquer alteração do laudo) para acelerar
    downloads repetidos e anexos em alertas por e-mail sem gravar arquivo em disco.
    """
    laudo = dados_contexto.get('laudo') if isinstance(dados_contexto, dict) else None
    codigo_cache = getattr(laudo, 'codigo_laudo', None) if usar_cache else None

    if codigo_cache:
        with _CACHE_PDF_STORE.lock:
            mapa_pdf = _CACHE_PDF_STORE.obter(criar=False)
            if mapa_pdf and codigo_cache in mapa_pdf:
                mapa_pdf.move_to_end(codigo_cache)
                return io.BytesIO(mapa_pdf[codigo_cache])

    html_conteudo = render_template('relatorio_pdf.html', **dados_contexto)
    # Substitui caracteres ausentes nas fontes core do xhtml2pdf (Helvetica)
    html_conteudo = (
        html_conteudo.replace('≥', '>=')
        .replace('≤', '<=')
        .replace('•', '-')
        .replace('&bull;', '-')
    )
    pdf_buffer = io.BytesIO()

    pisa_status = pisa.CreatePDF(
        src=html_conteudo,
        dest=pdf_buffer,
        encoding='utf-8',
        link_callback=_link_callback_pdf_seguro,
    )

    if pisa_status.err:
        raise RuntimeError(f"Ocorreu um erro ao gerar o PDF com xhtml2pdf (código de erro: {pisa_status.err})")

    pdf_bytes = pdf_buffer.getvalue()
    if codigo_cache:
        with _CACHE_PDF_STORE.lock:
            mapa_pdf = _CACHE_PDF_STORE.obter(criar=True)
            mapa_pdf[codigo_cache] = pdf_bytes
            mapa_pdf.move_to_end(codigo_cache)
            while len(mapa_pdf) > _MAX_PDFS_CACHE_SESSAO:
                mapa_pdf.popitem(last=False)

    pdf_buffer.seek(0)
    return pdf_buffer


_REGEX_TEM_MEDICAO_PDF = re.compile(
    r'(?:mg/L|u\.?pH|°C|mL/L|UNT)\s+(?:[<>]\s*)?[+-]?\d',
    re.IGNORECASE,
)


def _trecho_tem_medicoes(trecho: str) -> bool:
    """Verifica se um bloco de texto extraído do PDF contém ao menos uma linha analítica com unidade e número."""
    return bool(trecho and _REGEX_TEM_MEDICAO_PDF.search(trecho))


_PADRAO_EFLUENTE_PDF = re.compile(
    r'(?:RESULTADOS?\s+DE\s+EFLUENTES?|EFLUENTES?\s*\(?P1|EFLUENTE\s+BRUTO[^\n]*TRATADO|P1\s*BRUTO[^\n]*P2)',
    re.IGNORECASE,
)
_PADRAO_RIO_PDF = re.compile(
    r'(?:CORPO\s+RECEPTOR[^\n]*(?:P3|P4|MONTANTE|JUSANTE)|(?:MONITORAMENTO|AVALIA[ÇC][ÃA]O|RESULTADOS?)[^\n]*(?:CORPO\s+RECEPTOR|RIO\s+PIRACICABA)|P3\s*(?:\(?MONTANTE\)?)?[^\n]*(?:P4|JUSANTE))',
    re.IGNORECASE,
)


def separar_secoes_pdf(texto_completo: str, textos_paginas: list) -> tuple:
    """
    Localiza as seções de Efluentes (P1/P2) e Corpo Receptor (P3/P4) pelos títulos
    no texto completo, validando a presença de medições para ignorar menções na capa.
    """
    efl_matches = list(_PADRAO_EFLUENTE_PDF.finditer(texto_completo))
    rio_matches = list(_PADRAO_RIO_PDF.finditer(texto_completo))

    # Prioriza pares onde ambas as seções realmente possuem tabelas de medições (ignora menções na capa)
    if efl_matches and rio_matches:
        for me in efl_matches:
            for mr in rio_matches:
                if me.start() < mr.start():
                    bloco_efl = texto_completo[me.start():mr.start()]
                    bloco_rio = texto_completo[mr.start():]
                    if _trecho_tem_medicoes(bloco_efl) and _trecho_tem_medicoes(bloco_rio):
                        return bloco_efl, bloco_rio
        for mr in rio_matches:
            for me in efl_matches:
                if mr.start() < me.start():
                    bloco_rio = texto_completo[mr.start():me.start()]
                    bloco_efl = texto_completo[me.start():]
                    if _trecho_tem_medicoes(bloco_rio) and _trecho_tem_medicoes(bloco_efl):
                        return bloco_efl, bloco_rio

    for me in efl_matches:
        bloco_efl = texto_completo[me.start():]
        if _trecho_tem_medicoes(bloco_efl):
            return bloco_efl, ""

    for mr in rio_matches:
        bloco_rio = texto_completo[mr.start():]
        if _trecho_tem_medicoes(bloco_rio):
            antes = texto_completo[:mr.start()]
            return (antes if _trecho_tem_medicoes(antes) else ""), bloco_rio

    texto_p2 = textos_paginas[1] if len(textos_paginas) >= 2 else texto_completo
    texto_p3 = textos_paginas[2] if len(textos_paginas) >= 3 else ""
    return texto_p2, texto_p3


def _padronizar_unidade_pdf(unid: str) -> str:
    u_low = (unid or '').strip().lower()
    mapa_u = {'mg/l': 'mg/L', 'ml/l': 'mL/L', 'u.ph': 'u.pH', 'uph': 'u.pH', '°c': '°C', 'ºc': '°C', 'unt': 'UNT'}
    return mapa_u.get(u_low, (unid or '').strip())


def _extrair_texto_pdf(origem_pdf) -> tuple[str, list[str]]:
    """Abre o PDF via pypdf com proteções contra senha, corrupção e excesso de páginas ou texto."""
    try:
        reader = pypdf.PdfReader(origem_pdf)
    except (pypdf.errors.PdfReadError, KeyError, ValueError, TypeError, RecursionError, OverflowError) as exc:
        raise ValueError("O arquivo PDF está corrompido ou incompleto e não pôde ser lido.") from exc

    if reader.is_encrypted:
        try:
            if not reader.decrypt(""):
                raise ValueError("O arquivo PDF está protegido por senha. Envie uma versão desbloqueada do laudo.")
        except ValueError:
            raise
        except Exception:
            raise ValueError("O arquivo PDF está protegido por senha. Envie uma versão desbloqueada do laudo.")

    num_paginas = len(reader.pages)
    if num_paginas == 0:
        raise ValueError("O arquivo PDF enviado está vazio ou não possui páginas legíveis.")
    if num_paginas > _MAX_PDF_PAGINAS:
        raise ValueError(
            f"O PDF enviado possui {num_paginas} páginas e excede o limite máximo suportado de {_MAX_PDF_PAGINAS} páginas."
        )

    textos_paginas = []
    total_chars = 0
    for pagina in reader.pages:
        try:
            txt = pagina.extract_text() or ""
        except pypdf.errors.FileNotDecryptedError:
            raise ValueError("O arquivo PDF está protegido por senha. Envie uma versão desbloqueada do laudo.")
        except (pypdf.errors.PdfReadError, KeyError, ValueError, TypeError, RecursionError, OverflowError) as exc:
            raise ValueError("O arquivo PDF está corrompido ou incompleto e não pôde ser lido.") from exc
        txt = (
            txt.replace('\u00a0', ' ')
            .replace('\u200b', '')
            .replace('\u2212', '-')
            .replace('\u2014', '-')
            .replace('\u2013', '-')
            .replace('\u2264', '<=')
            .replace('\u2265', '>=')
            .replace('\u00baC', '°C')
            .replace('\u00bac', '°C')
        )
        total_chars += len(txt)
        if total_chars > _MAX_PDF_TEXTO_CHARS:
            raise ValueError("O volume de texto extraído do PDF excede o limite seguro de processamento.")
        textos_paginas.append(txt)

    texto_completo = "\n".join(textos_paginas)
    if not texto_completo.strip():
        raise ValueError(
            "O PDF enviado não possui texto legível (possivelmente é um arquivo escaneado ou imagem). "
            "Envie um laudo em PDF com texto selecionável."
        )
    return texto_completo, textos_paginas


_CACHE_CASADOR_CHAVE = None
_CACHE_CASADOR_FN = None


def _montar_casador_parametros(todos_limites: list | tuple):
    """
    Cria e mantém em cache uma função de casamento com pré-compilação de regexes,
    atalho O(1) para correspondência exata e pré-checagem de substring antes de cada regex.
    """
    global _CACHE_CASADOR_CHAVE, _CACHE_CASADOR_FN
    if isinstance(todos_limites, tuple) and _CACHE_CASADOR_CHAVE is todos_limites and _CACHE_CASADOR_FN is not None:
        return _CACHE_CASADOR_FN

    limites_ordenados = sorted(todos_limites, key=lambda l: len(l.parametro), reverse=True)
    mapa_exato = {}
    regras_param = []
    regras_sinonimos = []
    regras_simbolos = []

    def _compilar_termo(termo_norm: str) -> re.Pattern:
        return re.compile(r'(?<![a-z0-9.])' + re.escape(termo_norm) + r'(?![a-z0-9])')

    for regra in limites_ordenados:
        p_norm = getattr(regra, 'parametro_norm', None) or normalizar_texto(regra.parametro)
        if p_norm:
            mapa_exato[p_norm] = regra
            regras_param.append((p_norm, _compilar_termo(p_norm), regra))
        if regra.sinonimos:
            for sin in regra.sinonimos.split('|'):
                sin_norm = normalizar_texto(sin)
                if sin_norm:
                    mapa_exato.setdefault(sin_norm, regra)
                    regras_sinonimos.append((sin_norm, _compilar_termo(sin_norm), regra))
        if regra.simbolo and len(regra.simbolo) > 1:
            simb_norm = normalizar_texto(regra.simbolo)
            if simb_norm:
                mapa_exato.setdefault(simb_norm, regra)
                regras_simbolos.append((simb_norm, _compilar_termo(simb_norm), regra))

    regras_sinonimos.sort(key=lambda item: len(item[0]), reverse=True)
    todas_regras_busca = tuple(regras_param + regras_sinonimos + regras_simbolos)

    def casar_limite_legal(texto_linha):
        t_norm = normalizar_texto(texto_linha)
        if not t_norm:
            return None
        exato = mapa_exato.get(t_norm)
        if exato is not None:
            return exato
        for termo_norm, padrao, regra in todas_regras_busca:
            if termo_norm in t_norm and padrao.search(t_norm):
                return regra
        return None

    if isinstance(todos_limites, tuple):
        _CACHE_CASADOR_CHAVE = todos_limites
        _CACHE_CASADOR_FN = casar_limite_legal
    return casar_limite_legal


def _criar_registro_medicao(
    codigo_laudo: str,
    data_coleta: date,
    ponto_coleta: str,
    regra,
    nome_param: str,
    valor_medido: float | None,
    valor_texto: str | None,
    unidade: str,
    avaliacao: dict | None = None,
) -> dict:
    """Constrói um dicionário padronizado de medição extraída de PDF."""
    av = avaliacao or {}
    return {
        'codigo_laudo': codigo_laudo,
        'data_coleta': data_coleta,
        'ponto_coleta': ponto_coleta,
        'parametro_id': regra.id if regra else None,
        'parametro': nome_param,
        'valor_medido': valor_medido,
        'valor_texto': valor_texto,
        'unidade': unidade,
        'status_conformidade': av.get('status_conformidade', 'Informativo'),
        'em_conformidade': av.get('em_conformidade'),
        'norma_violada': av.get('norma_violada'),
        'alerta': av.get('alerta'),
        'norma_mais_restritiva': regra.norma_mais_restritiva if regra else None,
    }


def _parsear_data_pdf(data_str: str) -> date:
    """Converte string de data extraída de cabeçalho PDF com fallback seguro para a data atual."""
    if data_str and not any(ph in data_str.upper() for ph in ['DD/', 'AAAA', 'MM/']):
        for fmt in ('%d/%m/%Y', '%Y-%m-%d', '%d-%m-%Y'):
            try:
                return datetime.strptime(data_str, fmt).date()
            except ValueError:
                pass
    return date.today()


_QUEBRAS_PARAMETROS_PDF = (
    (r'DBO\s*\n\s*5,20', 'DBO5,20'),
    (r'Materiais\s*\n\s*Sediment[áa]veis', 'Materiais Sedimentáveis'),
    (r'S[óo]lidos\s*\n\s*Suspensos\s*\n?\s*Totais', 'Sólidos Suspensos Totais'),
    (r'S[óo]lidos Suspensos\s*\n\s*Totais', 'Sólidos Suspensos Totais'),
    (r'[ÓO]leos\s*\n\s*e\s*Graxas(?:\s*\n?\s*\(Minerais\))?', 'Óleos e Graxas (Minerais)'),
    (r'[ÓO]leos e Graxas\s*\n\s*\(Minerais\)', 'Óleos e Graxas (Minerais)'),
    (r'Nitrog[êe]nio\s*\n\s*Amoniacal(?:\s*\n?\s*Total)?', 'Nitrogênio Amoniacal Total'),
    (r'Nitrog[êe]nio Amoniacal\s*\n\s*Total', 'Nitrogênio Amoniacal Total'),
    (r'Ferro Dissolvido\s*\n\s*\(Fe\)', 'Ferro Dissolvido (Fe)'),
    (r'Mangan[êe]s Dissolvido\s*\n\s*\(Mn\)', 'Manganês Dissolvido (Mn)'),
    (r'Cobre Dissolvido\s*\n\s*\(Cu\)', 'Cobre Dissolvido (Cu)'),
    (r'Zinco Total\s*\n\s*\(Zn\)', 'Zinco Total (Zn)'),
    (r'Cromo\s*\n\s*Hexavalente(?:\s*\n?\s*\(Cr\s*6\+\s*\))?', 'Cromo Hexavalente (Cr6+)'),
    (r'Cromo Hexavalente\s*\n\s*\(Cr\s*6\+\s*\)', 'Cromo Hexavalente (Cr6+)'),
    (r'Chumbo Total\s*\n\s*\(Pb\)', 'Chumbo Total (Pb)'),
    (r'N[íi]quel Total\s*\n\s*\(Ni\)', 'Níquel Total (Ni)'),
    (r'Fluoreto Total\s*\n\s*\(F-\)', 'Fluoreto Total (F-)'),
    (r'Fen[óo]is\s*\n\s*Totais', 'Fenóis Totais'),
    (r'Cianeto Total\s*\n\s*\(CN-\)', 'Cianeto Total (CN-)'),
    (r'Merc[úu]rio Total\s*\n\s*\(Hg\)', 'Mercúrio Total (Hg)'),
    (r'Oxig[êe]nio\s*\n\s*Dissolvido(?:\s*\n?\s*\(OD\))?', 'Oxigênio Dissolvido (OD)'),
    (r'Oxig[êe]nio Dissolvido\s*\n\s*\(OD\)', 'Oxigênio Dissolvido (OD)'),
    (r'F[óo]sforo\s*\n\s*Total', 'Fósforo Total'),
)


_QUEBRAS_PARAMETROS_PDF_COMPILADAS = tuple(
    (re.compile(padrao, re.IGNORECASE), uniao) for padrao, uniao in _QUEBRAS_PARAMETROS_PDF
)
_REGEX_VAL_UNID_SYS = re.compile(r'^([<>]?\s*[+-]?\d+(?:[.,]\d+)*(?:e[+-]?\d+)?)\s+(mg/L|u\.?pH|°C|mL/L|UNT|%)$', re.IGNORECASE)
_REGEX_UNID_PURA_SYS = re.compile(r'^(mg/L|u\.?pH|°C|mL/L|UNT|%)$', re.IGNORECASE)
_REGEX_VAL_PURO_SYS = re.compile(r'^[<>]?\s*[+-]?\d+(?:[.,]\d+)*(?:e[+-]?\d+)?$', re.IGNORECASE)
_REGEX_PCT_SYS = re.compile(r'^[+-]?\d+(?:[.,]\d+)?%$')
_REGEX_DELTA_SYS = re.compile(r'^[+-]\d+(?:[.,]\d+)?(?:\s*\(|$)')
_REGEX_P1_P2_PDF = re.compile(
    r'\s+(mg/L|u\.?pH|°C|mL/L|UNT)\s+((?:[<>]\s*)?[+-]?\d+(?:[.,]\d+)*)\s+((?:[<>]\s*)?[+-]?\d+(?:[.,]\d+)*)',
    re.IGNORECASE,
)
_REGEX_P3_P4_PDF = re.compile(
    r'\s+(mg/L|u\.?pH|°C|mL/L|UNT)\s+((?:[<>]\s*)?[+-]?\d+(?:[.,]\d+)*)\s+((?:[<>]\s*)?[+-]?\d+(?:[.,]\d+)*)(?:[ \t]+[\+\-]?\d+(?:[.,]\d+)*)?',
    re.IGNORECASE,
)


def _parsear_pdf_sistema(texto_completo: str, casar_limite_legal) -> tuple[dict, list, list, list]:
    """Interpreta PDFs gerados pelo próprio sistema (relatorio_pdf.html) preservando os pontos P1 a P4."""
    prox_rotulo_sys = (
        r'(?=\s+(?:Código do Laudo|Mês Referência|Data da Coleta|Laboratório|Unidade|Corpo Receptor)\s*:|\r?\n|$)'
    )

    def buscar_linha_seguinte(rotulo, default=""):
        m = re.search(rf'{rotulo}:[ \t]*([^\n]+?){prox_rotulo_sys}', texto_completo)
        if not m:
            m = re.search(rf'{rotulo}:\s*\r?\n\s*([^\n]+?){prox_rotulo_sys}', texto_completo)
        if not m:
            return default
        val = m.group(1).strip()
        if not val or val.endswith(':'):
            return default
        return val

    codigo_campanha = sanitizar_codigo_laudo(buscar_linha_seguinte('Código do Laudo', 'LAUDO-PDF'), fallback='LAUDO-PDF')
    mes_referencia = buscar_linha_seguinte('Mês Referência', date.today().strftime('%Y-%m'))[:32]
    data_coleta = _parsear_data_pdf(buscar_linha_seguinte('Data da Coleta', ''))
    meta = {
        'codigo_laudo': codigo_campanha,
        'mes_referencia': mes_referencia,
        'data_coleta': data_coleta,
        'laboratorio': buscar_linha_seguinte('Laboratório', 'Laboratório Acreditado')[:150],
        'unidade_monitorada': buscar_linha_seguinte('Unidade', 'ETE Industrial')[:150],
        'corpo_receptor': buscar_linha_seguinte('Corpo Receptor', 'Rio Piracicaba (Classe 2)')[:150],
    }

    linhas_sys = [l.strip() for l in texto_completo.splitlines() if l.strip()]
    regex_val_unid = _REGEX_VAL_UNID_SYS
    regex_unid_pura = _REGEX_UNID_PURA_SYS
    regex_val_puro = _REGEX_VAL_PURO_SYS

    cabecalhos_sys = {
        'Parâmetro', 'Entrada P1 (Bruto)', 'Saída P2 (Tratado)', 'Eficiência (%)',
        'Avaliação', 'Montante (P3)', 'Jusante (P4)', 'Variação', 'Limite Classe 2',
        'Diagnóstico', 'Parâmetro Químico / Físico', 'Resultado Medido', 'Unidade',
        'Situação Legal'
    }
    status_sys = {'conforme', 'nao conforme', 'informativo', 'sem dados', 'normal', 'atencao', 'impacto', 'operacional'}

    def _eh_linha_ruido_sys(txt_linha: str) -> bool:
        norm_l = normalizar_texto(txt_linha)
        return (
            txt_linha in cabecalhos_sys
            or norm_l in status_sys
            or txt_linha.startswith((
                'Aviso:', '- Aviso:', '• Aviso:', '(+', '(-', '(novo aporte)',
                '<=', '>=', 'Não tabelado',
            ))
            or norm_l.startswith(('conforme (', 'nao conforme ('))
            or bool(_REGEX_PCT_SYS.match(txt_linha))
            or bool(_REGEX_DELTA_SYS.match(txt_linha))
        )

    def _resolver_rotulo_sys(indice_atual: int, ultima_pos_consumida: int) -> str:
        partes = []
        k = indice_atual
        while k >= ultima_pos_consumida and len(partes) < 2:
            cand = linhas_sys[k]
            if _eh_linha_ruido_sys(cand) or regex_val_unid.match(cand) or regex_unid_pura.match(cand):
                break
            partes.append(cand)
            if casar_limite_legal(' '.join(reversed(partes))) is not None:
                break
            k -= 1
        return ' '.join(reversed(partes)).strip() if partes else linhas_sys[indice_atual]

    medicoes_extraidas = []
    alertas_nao_conformidade = []
    pares_rio_sys = []
    secao_atual = None
    em_aviso = False
    ultima_consumida = 0
    i = 0

    while i < len(linhas_sys):
        linha = linhas_sys[i]
        if linha.startswith('1. Eficiência de Tratamento'):
            secao_atual, em_aviso = 'eficiencia', False
            i += 1
            ultima_consumida = i
            continue
        if linha.startswith('2. Avaliação do Corpo Receptor'):
            secao_atual, em_aviso = 'rio', False
            i += 1
            ultima_consumida = i
            continue
        if linha.startswith('3. Resultados Analíticos'):
            secao_atual, em_aviso = 'p2', False
            i += 1
            ultima_consumida = i
            continue
        if linha.startswith('Legislações aplicadas:') or linha.startswith('Documento gerado'):
            secao_atual, em_aviso = None, False
            i += 1
            ultima_consumida = i
            continue

        # Controla linhas quebradas de avisos no rio (independentemente da palavra inicial da continuação)
        if linha.startswith(('Aviso:', '- Aviso:', '• Aviso:')):
            em_aviso = True
            i += 1
            ultima_consumida = i
            continue

        if em_aviso:
            eh_inicio_linha_rio = (
                secao_atual == 'rio'
                and i + 2 < len(linhas_sys)
                and bool(regex_val_unid.match(linhas_sys[i + 1]))
                and bool(regex_val_unid.match(linhas_sys[i + 2]))
            )
            eh_rotulo_quebrado_rio = (
                secao_atual == 'rio'
                and i + 3 < len(linhas_sys)
                and bool(regex_val_unid.match(linhas_sys[i + 2]))
                and bool(regex_val_unid.match(linhas_sys[i + 3]))
                and casar_limite_legal(f"{linha} {linhas_sys[i + 1]}") is not None
            )
            if eh_inicio_linha_rio or eh_rotulo_quebrado_rio:
                em_aviso = False
            else:
                i += 1
                ultima_consumida = i
                continue

        if _eh_linha_ruido_sys(linha):
            i += 1
            ultima_consumida = i
            continue

        if secao_atual == 'eficiencia' and i + 2 < len(linhas_sys):
            m1 = regex_val_unid.match(linhas_sys[i + 1])
            m2 = regex_val_unid.match(linhas_sys[i + 2])
            if m1 and m2:
                rotulo = _resolver_rotulo_sys(i, ultima_consumida)
                regra = casar_limite_legal(rotulo)
                nome_param = regra.parametro if regra else rotulo
                v1_num, v1_txt = converter_numero_br(m1.group(1))
                unidade = _padronizar_unidade_pdf(m1.group(2))
                medicoes_extraidas.append(
                    _criar_registro_medicao(codigo_campanha, data_coleta, 'P1', regra, nome_param, v1_num, v1_txt, unidade)
                )
                i += 3
                ultima_consumida = i
                continue

        elif secao_atual == 'rio' and i + 2 < len(linhas_sys):
            m3 = regex_val_unid.match(linhas_sys[i + 1])
            m4 = regex_val_unid.match(linhas_sys[i + 2])
            if m3 and m4:
                rotulo = _resolver_rotulo_sys(i, ultima_consumida)
                regra = casar_limite_legal(rotulo)
                nome_param = regra.parametro if regra else rotulo
                v3_num, v3_txt = converter_numero_br(m3.group(1))
                v4_num, v4_txt = converter_numero_br(m4.group(1))
                unidade = _padronizar_unidade_pdf(m4.group(2) or m3.group(2))
                medicoes_extraidas.append(
                    _criar_registro_medicao(codigo_campanha, data_coleta, 'P3', regra, nome_param, v3_num, v3_txt, unidade)
                )
                medicoes_extraidas.append(
                    _criar_registro_medicao(codigo_campanha, data_coleta, 'P4', regra, nome_param, v4_num, v4_txt, unidade)
                )
                if v3_num is not None and v4_num is not None:
                    pares_rio_sys.append((regra, nome_param, v3_num, v4_num, unidade))
                i += 3
                ultima_consumida = i
                continue

        elif secao_atual == 'p2' and i + 2 < len(linhas_sys):
            val_cand = linhas_sys[i + 1]
            unid_cand = linhas_sys[i + 2]
            eh_valor_valido = (
                bool(regex_val_puro.match(val_cand))
                or normalizar_texto(val_cand) in ('sem dados', 'nd', 'ausente', 'nao detectado', 'n/a', '-')
                or bool(regex_unid_pura.match(unid_cand))
            )
            if eh_valor_valido and not _eh_linha_ruido_sys(val_cand) and (
                bool(regex_unid_pura.match(unid_cand)) or bool(regex_val_puro.match(val_cand)) or normalizar_texto(val_cand) == 'sem dados'
            ):
                rotulo = _resolver_rotulo_sys(i, ultima_consumida)
                regra = casar_limite_legal(rotulo)
                nome_param = regra.parametro if regra else rotulo
                unid_eh_status = normalizar_texto(unid_cand) in status_sys
                unidade_std = (regra.unidade if regra else '') if unid_eh_status else _padronizar_unidade_pdf(unid_cand)
                v2_num, v2_txt = converter_numero_br(val_cand)
                avaliacao = regra.avaliar_p2(v2_num) if regra else None
                if avaliacao and avaliacao['status_conformidade'] == "Não Conforme":
                    alertas_nao_conformidade.append({
                        'mes': mes_referencia,
                        'ponto': 'P2',
                        'parametro': nome_param,
                        'valor': v2_num,
                        'unidade': unidade_std,
                        'norma_violada': avaliacao['norma_violada'],
                        'mensagem': avaliacao['alerta']
                    })
                medicoes_extraidas.append(
                    _criar_registro_medicao(codigo_campanha, data_coleta, 'P2', regra, nome_param, v2_num, v2_txt, unidade_std, avaliacao)
                )
                i += 3 if unid_eh_status else 4
                ultima_consumida = i
                continue

        i += 1

    # Classifica impactos do rio após ler P2 para incluir a concentração tratada nos alertas de atenção
    p2_valores_sys = {}
    for m in medicoes_extraidas:
        if m['ponto_coleta'] == 'P2':
            p2_valores_sys.setdefault(m['parametro'], m['valor_medido'])

    impactos_rio = []
    for regra, nome_param, v3_num, v4_num, unidade in pares_rio_sys:
        item_impacto = classificar_impacto_rio(
            regra, nome_param, v3_num, v4_num, unidade, v2=p2_valores_sys.get(nome_param)
        )
        item_impacto['mes'] = mes_referencia
        impactos_rio.append(item_impacto)

    return meta, medicoes_extraidas, alertas_nao_conformidade, impactos_rio


def _parsear_pdf_laboratorio(
    texto_completo: str,
    texto_efluentes: str,
    texto_rio: str,
    casar_limite_legal,
) -> tuple[dict, list, list, list]:
    """Interpreta laudos laboratoriais externos em PDF (Efluentes P1/P2 e Corpo Receptor P3/P4)."""
    def buscar_campo(padrao, default=""):
        m = re.search(padrao, texto_completo)
        if m:
            val = m.group(1).strip()
            val = re.sub(r'^\[|\]$', '', val).strip(' :')
            return val or default
        return default

    prox_campo = r'(?=\s+(?:Código do Laudo|Data da Coleta|Unidade Monitorada|Campanha\s*/\s*Mês|Corpo Receptor|Laboratório)\b|\r?\n|$)'
    codigo_laudo_bruto = buscar_campo(rf'Código do Laudo\s*:?\s*\[?(.*?)\]?{prox_campo}', 'LAUDO-PDF')
    data_coleta = _parsear_data_pdf(buscar_campo(rf'Data da Coleta\s*:?\s*\[?(.*?)\]?{prox_campo}', ''))
    unidade_monitorada = buscar_campo(rf'Unidade Monitorada\s*:?\s*\[?(.*?)\]?{prox_campo}', 'ETE Industrial')[:150]
    campanha_mes_str = buscar_campo(rf'Campanha\s*/\s*Mês\s*:?\s*\[?(.*?)\]?{prox_campo}', '')
    corpo_receptor = buscar_campo(rf'Corpo Receptor\s*:?\s*\[?(.*?)\]?{prox_campo}', 'Rio Piracicaba (Classe 2)')[:150]
    laboratorio = buscar_campo(rf'Laboratório\s*:?\s*\[?(.*?)\]?{prox_campo}', 'Laboratório Acreditado')[:150]

    mes_referencia = data_coleta.strftime('%Y-%m')
    if campanha_mes_str and not any(ph in campanha_mes_str.upper() for ph in ['MM/', 'AAAA']):
        m_mes = re.search(r'(\d{2})[/-](\d{4})', campanha_mes_str)
        if m_mes and 1 <= int(m_mes.group(1)) <= 12:
            mes_referencia = f"{m_mes.group(2)}-{m_mes.group(1)}"
        else:
            m_iso_mes = re.match(r'^(\d{4})[-/](\d{2})$', campanha_mes_str)
            if m_iso_mes and 1 <= int(m_iso_mes.group(2)) <= 12:
                mes_referencia = f"{m_iso_mes.group(1)}-{m_iso_mes.group(2)}"

    eh_placeholder_codigo = (
        not codigo_laudo_bruto
        or bool(re.search(r'\b(ANO|XXXX|NNNN|MODELO)\b', codigo_laudo_bruto, re.IGNORECASE))
        or codigo_laudo_bruto.upper() in ('LAUDO-ANO-001', 'LAUDO-001', 'LAUDO-PDF')
    )
    if eh_placeholder_codigo:
        codigo_campanha = sanitizar_codigo_laudo(f"CAMP-{mes_referencia}", fallback="CAMP-PDF")
    else:
        codigo_campanha = sanitizar_codigo_laudo(codigo_laudo_bruto, fallback=f"CAMP-{mes_referencia}")

    meta = {
        'codigo_laudo': codigo_campanha,
        'mes_referencia': mes_referencia,
        'data_coleta': data_coleta,
        'laboratorio': laboratorio,
        'unidade_monitorada': unidade_monitorada,
        'corpo_receptor': corpo_receptor,
    }

    def _unir_quebras(texto: str) -> str:
        tratado = texto
        for padrao_quebra, uniao in _QUEBRAS_PARAMETROS_PDF_COMPILADAS:
            tratado = padrao_quebra.sub(uniao, tratado)
        return tratado

    def _extrair_rotulo_anterior(texto: str, inicio_match: int, limite_esq: int) -> str:
        trecho = texto[max(limite_esq, inicio_match - 120):inicio_match]
        linhas = [l.strip() for l in trecho.splitlines() if l.strip()]
        return linhas[-1] if linhas else ""

    t2_tratado = _unir_quebras(texto_efluentes)
    # Ancora a busca na unidade + valores (execução O(n) instantânea, imune a ReDoS)
    pares_efluente = []
    pos_fim_ant = 0
    for m in _REGEX_P1_P2_PDF.finditer(t2_tratado):
        raw_param = _extrair_rotulo_anterior(t2_tratado, m.start(), pos_fim_ant)
        pos_fim_ant = m.end()
        if not raw_param:
            continue
        regra = casar_limite_legal(raw_param)
        nome_param = regra.parametro if regra else ' '.join(raw_param.split()).strip()
        unidade = _padronizar_unidade_pdf(m.group(1))
        v1_num, v1_txt = converter_numero_br(m.group(2))
        v2_num, v2_txt = converter_numero_br(m.group(3))
        pares_efluente.append((regra, nome_param, unidade, v1_num, v1_txt, v2_num, v2_txt))

    eficiencias_pre_map = {}
    for regra, nome_param, _, v1_num, _, v2_num, _ in pares_efluente:
        if regra and regra.calcula_eficiencia and v1_num is not None and v2_num is not None and v1_num > 0 and v2_num >= 0:
            eficiencias_pre_map[nome_param] = regra.avaliar_eficiencia(v1_num, v2_num)['eficiencia_pct']

    medicoes_extraidas = []
    alertas_nao_conformidade = []
    p2_valores_map = {}
    for regra, nome_param, unidade, v1_num, v1_txt, v2_num, v2_txt in pares_efluente:
        p2_valores_map.setdefault(nome_param, v2_num)
        medicoes_extraidas.append(
            _criar_registro_medicao(codigo_campanha, data_coleta, 'P1', regra, nome_param, v1_num, v1_txt, unidade)
        )
        avaliacao = regra.avaliar_p2(v2_num, eficiencia_pct=eficiencias_pre_map.get(nome_param)) if regra else None
        if avaliacao and avaliacao['status_conformidade'] == "Não Conforme":
            alertas_nao_conformidade.append({
                'mes': mes_referencia,
                'ponto': 'P2',
                'parametro': nome_param,
                'valor': v2_num,
                'unidade': unidade,
                'norma_violada': avaliacao['norma_violada'],
                'mensagem': avaliacao['alerta']
            })
        medicoes_extraidas.append(
            _criar_registro_medicao(codigo_campanha, data_coleta, 'P2', regra, nome_param, v2_num, v2_txt, unidade, avaliacao)
        )

    t3_tratado = _unir_quebras(texto_rio)
    impactos_rio = []
    pos_fim_rio = 0
    for m in _REGEX_P3_P4_PDF.finditer(t3_tratado):
        raw_param = _extrair_rotulo_anterior(t3_tratado, m.start(), pos_fim_rio)
        pos_fim_rio = m.end()
        if not raw_param:
            continue
        regra = casar_limite_legal(raw_param)
        nome_param = regra.parametro if regra else ' '.join(raw_param.split()).strip()
        unidade = _padronizar_unidade_pdf(m.group(1))
        v3_num, v3_txt = converter_numero_br(m.group(2))
        v4_num, v4_txt = converter_numero_br(m.group(3))
        medicoes_extraidas.append(
            _criar_registro_medicao(codigo_campanha, data_coleta, 'P3', regra, nome_param, v3_num, v3_txt, unidade)
        )
        medicoes_extraidas.append(
            _criar_registro_medicao(codigo_campanha, data_coleta, 'P4', regra, nome_param, v4_num, v4_txt, unidade)
        )
        if v3_num is not None and v4_num is not None:
            item_impacto = classificar_impacto_rio(
                regra, nome_param, v3_num, v4_num, unidade, v2=p2_valores_map.get(nome_param)
            )
            item_impacto['mes'] = mes_referencia
            impactos_rio.append(item_impacto)

    return meta, medicoes_extraidas, alertas_nao_conformidade, impactos_rio


def _calcular_eficiencias_pdf(
    medicoes_extraidas: list,
    alertas_nao_conformidade: list,
    todos_limites: list,
    mes_referencia: str,
    eh_relatorio_sistema: bool,
) -> list:
    """Calcula eficiências P1 vs P2 para parâmetros de carga e reavalia metas legais na reimportação."""
    p1_map = {}
    p1_unid_map = {}
    p2_map = {}
    for m in medicoes_extraidas:
        if m['ponto_coleta'] == 'P1':
            p1_map.setdefault(m['parametro'], m['valor_medido'])
            p1_unid_map.setdefault(m['parametro'], m['unidade'])
        elif m['ponto_coleta'] == 'P2':
            p2_map.setdefault(m['parametro'], m['valor_medido'])

    eficiencias_calculadas = []
    for regra in todos_limites:
        if not regra.calcula_eficiencia:
            continue
        nome_oficial = regra.parametro
        if nome_oficial not in p1_map or nome_oficial not in p2_map:
            continue
        v1 = p1_map[nome_oficial]
        v2 = p2_map[nome_oficial]
        if v1 is None or v2 is None or v1 <= 0 or v2 < 0:
            continue

        avaliacao_ef = regra.avaliar_eficiencia(v1, v2)
        ef_pct = avaliacao_ef['eficiencia_pct']
        if ef_pct is None:
            continue

        eficiencias_calculadas.append({
            'parametro': nome_oficial,
            'entrada_p1': v1,
            'saida_p2': v2,
            'unidade': p1_unid_map.get(nome_oficial) or regra.unidade or 'mg/L',
            'eficiencia_pct': ef_pct,
            'avaliacao': avaliacao_ef['avaliacao'],
            'atingiu_meta': avaliacao_ef['atingiu_meta'],
            'mes': mes_referencia
        })

        # Na reimportação do PDF do próprio sistema, reavalia P2 caso haja meta de eficiência
        if eh_relatorio_sistema and regra.eficiencia_minima_pct is not None:
            for m in medicoes_extraidas:
                if m['ponto_coleta'] == 'P2' and m['parametro'] == nome_oficial:
                    reav = regra.avaliar_p2(v2, eficiencia_pct=ef_pct)
                    if reav['status_conformidade'] == 'Não Conforme':
                        alerta_existente = next(
                            (a for a in alertas_nao_conformidade if a['parametro'] == nome_oficial and a['ponto'] == 'P2'),
                            None,
                        )
                        if alerta_existente:
                            alerta_existente['norma_violada'] = reav['norma_violada']
                            alerta_existente['mensagem'] = reav['alerta']
                        else:
                            alertas_nao_conformidade.append({
                                'mes': mes_referencia,
                                'ponto': 'P2',
                                'parametro': nome_oficial,
                                'valor': v2,
                                'unidade': m['unidade'],
                                'norma_violada': reav['norma_violada'],
                                'mensagem': reav['alerta']
                            })
                    m['status_conformidade'] = reav['status_conformidade']
                    m['em_conformidade'] = reav['em_conformidade']
                    m['norma_violada'] = reav['norma_violada']
                    m['alerta'] = reav['alerta']

    return eficiencias_calculadas


def extrair_dados_pdf_laudo(origem_pdf, nome_arquivo: str = "laudo.pdf") -> dict:
    """
    Extrai metadados e resultados analíticos (P1 a P4) de arquivos PDF via pypdf.
    Identifica automaticamente tanto laudos laboratoriais quanto relatórios técnicos
    exportados pelo próprio sistema, recalculando eficiências, conformidade e impacto no rio.
    """
    texto_completo, textos_paginas = _extrair_texto_pdf(origem_pdf)
    todos_limites = LimiteLegal.listar_todos_cache()
    casar_limite_legal = _montar_casador_parametros(todos_limites)

    texto_compacto = _REGEX_ESPACOS_MULT.sub(' ', texto_completo)
    eh_relatorio_sistema = "RELATÓRIO TÉCNICO DE CONFORMIDADE AMBIENTAL" in texto_compacto

    if eh_relatorio_sistema:
        meta, medicoes_extraidas, alertas_nao_conformidade, impactos_rio = _parsear_pdf_sistema(
            texto_completo, casar_limite_legal
        )
    else:
        texto_efluentes, texto_rio = separar_secoes_pdf(texto_completo, textos_paginas)
        meta, medicoes_extraidas, alertas_nao_conformidade, impactos_rio = _parsear_pdf_laboratorio(
            texto_completo, texto_efluentes, texto_rio, casar_limite_legal
        )

    eficiencias_calculadas = _calcular_eficiencias_pdf(
        medicoes_extraidas,
        alertas_nao_conformidade,
        todos_limites,
        meta['mes_referencia'],
        eh_relatorio_sistema,
    )

    if not medicoes_extraidas:
        raise ValueError(
            "Nenhuma medição laboratorial (pontos P1 a P4) foi identificada neste PDF. "
            "Verifique se o documento contém as tabelas de resultados com valores e unidades."
        )

    mes_referencia = meta['mes_referencia']
    codigo_campanha = meta['codigo_laudo']
    data_coleta = meta['data_coleta']

    medicoes_p2_resumo = [
        {
            'mes': mes_referencia,
            'parametro': m['parametro'],
            'valor_medido': m['valor_medido'],
            'valor_texto': m['valor_texto'],
            'unidade': m['unidade'],
            'norma_mais_restritiva': m.get('norma_mais_restritiva') or 'Monitoramento',
            'status_conformidade': m['status_conformidade'],
        }
        for m in medicoes_extraidas
        if m['ponto_coleta'] == 'P2'
    ]

    return {
        'sucesso': True,
        'formato': 'pdf',
        'arquivo': nome_arquivo,
        'codigo_laudo': codigo_campanha,
        'data_coleta': data_coleta,
        'mes_referencia': mes_referencia,
        'unidade_monitorada': meta['unidade_monitorada'],
        'corpo_receptor': meta['corpo_receptor'],
        'laboratorio': meta['laboratorio'],
        'total_linhas': len(medicoes_extraidas),
        'campanhas_processadas': [mes_referencia],
        'medicoes': medicoes_extraidas,
        'medicoes_p2': medicoes_p2_resumo,
        'total_alertas': len(alertas_nao_conformidade),
        'alertas': alertas_nao_conformidade,
        'eficiencias': eficiencias_calculadas,
        'impactos_rio': impactos_rio,
        'relatorios_por_mes': {
            mes_referencia: {
                'codigo_laudo': codigo_campanha,
                'data_coleta': data_coleta.strftime('%d/%m/%Y'),
                'total_medicoes': len(medicoes_extraidas),
                'alertas': alertas_nao_conformidade,
                'eficiencias': eficiencias_calculadas,
                'impactos_rio': impactos_rio
            }
        }
    }


def importar_relatorio_pdf(origem_pdf, nome_arquivo: str = "laudo.pdf") -> dict:
    """
    Executa a leitura automática do PDF e carrega a campanha na sessão em memória,
    substituindo eventual leitura anterior de mesmo código sem gravar estado em disco.
    """
    dados = extrair_dados_pdf_laudo(origem_pdf, nome_arquivo)
    codigo_campanha = dados['codigo_laudo']
    mes_referencia = dados['mes_referencia']
    data_coleta = dados['data_coleta']

    medicoes_objs = [
        MedicaoSessao(
            codigo_laudo=codigo_campanha,
            data_coleta=data_coleta,
            ponto_coleta=m['ponto_coleta'],
            parametro_id=m['parametro_id'],
            parametro=m['parametro'],
            valor_medido=m['valor_medido'],
            valor_texto=m['valor_texto'],
            unidade=m['unidade'],
            status_conformidade=m['status_conformidade'],
            em_conformidade=m['em_conformidade'],
            norma_violada=m['norma_violada'],
            alerta=m['alerta'],
            norma_mais_restritiva=m.get('norma_mais_restritiva'),
        )
        for m in dados['medicoes']
    ]

    eficiencias_objs = [
        EficienciaSessao(
            codigo_laudo=codigo_campanha,
            data_referencia=data_coleta,
            parametro=ef['parametro'],
            unidade=ef['unidade'],
            entrada_p1=ef['entrada_p1'],
            saida_p2=ef['saida_p2'],
            eficiencia_percentual=ef['eficiencia_pct'],
            avaliacao=ef['avaliacao'],
            atingiu_meta=ef['atingiu_meta'],
        )
        for ef in dados['eficiencias']
    ]

    _salvar_laudos_sessao({
        codigo_campanha: LaudoSessao(
            codigo_laudo=codigo_campanha,
            unidade_monitorada=str(dados['unidade_monitorada'] or 'ETE Industrial')[:150],
            corpo_receptor=str(dados['corpo_receptor'] or 'Rio Piracicaba (Classe 2)')[:150],
            campanha_mes=str(mes_referencia or '')[:32],
            data_coleta=data_coleta,
            laboratorio=str(dados['laboratorio'] or 'Laboratório Acreditado')[:150],
            arquivo_origem=str(nome_arquivo)[:255],
            observacoes="Laudo importado automaticamente via módulo de extração PDF.",
            medicoes=medicoes_objs,
            eficiencias=eficiencias_objs,
            impactos_rio=dados['impactos_rio'],
        )
    })
    return dados


def obter_dados_dashboard(campanha_filtro: str = None, parametro_filtro: str = None) -> dict:
    """
    Agrega os indicadores ambientais das campanhas carregadas na sessão em memória
    para alimentar o Dashboard Ambiental (KPIs, gráficos dinâmicos e painel de alertas).
    """
    todos_laudos = listar_laudos_sessao(ordem_desc=False)

    if not todos_laudos:
        return {
            'possui_dados': False,
            'filtros': {
                'campanhas_disponiveis': [],
                'parametros_p2_disponiveis': [],
                'campanha_selecionada': 'todas',
                'parametro_selecionado': '',
            },
            'kpis': {
                'total_campanhas': 0,
                'total_medicoes_p2': 0,
                'total_avaliadas_p2': 0,
                'total_conformes_p2': 0,
                'total_nao_conformes_p2': 0,
                'total_informativos_p2': 0,
                'total_sem_dados_p2': 0,
                'taxa_conformidade_pct': None,
                'total_alertas_rio': 0,
                'total_atencao_rio': 0,
                'eficiencia_media_dbo': None,
                'eficiencia_media_dqo': None,
                'eficiencia_media_sst': None,
            },
            'graficos': {},
            'alertas_p2': [],
            'investigacoes_rio': [],
            'resumo_campanhas': [],
        }

    campanhas_disponiveis = [
        {
            'codigo_laudo': l.codigo_laudo,
            'campanha_mes': l.campanha_mes,
            'data_coleta': l.data_coleta.strftime('%d/%m/%Y'),
            'laboratorio': l.laboratorio or 'Laboratório Acreditado',
            'arquivo_origem': l.arquivo_origem or '',
        }
        for l in todos_laudos
    ]

    campanha_selecionada = campanha_filtro if (campanha_filtro and campanha_filtro != 'todas') else 'todas'
    if campanha_selecionada != 'todas':
        laudos_filtrados = [l for l in todos_laudos if l.codigo_laudo == campanha_selecionada]
        if not laudos_filtrados:
            laudos_filtrados = todos_laudos
            campanha_selecionada = 'todas'
    else:
        laudos_filtrados = todos_laudos

    parametros_p2_set = set()
    for l in todos_laudos:
        parametros_p2_set.update(l.p2_por_parametro.keys())
    parametros_p2_disponiveis = sorted(parametros_p2_set)

    if parametro_filtro and parametro_filtro in parametros_p2_set:
        parametro_selecionado = parametro_filtro
    elif 'DBO5,20' in parametros_p2_set:
        parametro_selecionado = 'DBO5,20'
    elif parametros_p2_disponiveis:
        parametro_selecionado = parametros_p2_disponiveis[0]
    else:
        parametro_selecionado = ''

    total_conformes_p2 = 0
    total_nao_conformes_p2 = 0
    total_informativos_p2 = 0
    total_sem_dados_p2 = 0
    total_medicoes_p2 = 0
    total_alertas_rio = 0
    total_atencao_rio = 0

    mapa_regras = LimiteLegal.montar_mapa_busca()
    params_eficiencia = list(LimiteLegal.listar_parametros_eficiencia())

    alertas_p2 = []
    investigacoes_rio = []
    contagem_violacoes_param = {}
    ef_valores_por_param = {p: [] for p in params_eficiencia}
    resumo_campanhas = []

    codigos_filtrados = {l.codigo_laudo for l in laudos_filtrados}

    for l in todos_laudos:
        medicoes_p2 = l.medicoes_p2
        impactos_l = l.impactos_rio
        conf_l = l.total_conformes_p2
        nconf_l = l.total_nao_conformes_p2
        sem_dados_l = l.total_sem_dados_p2
        info_l = l.total_informativos_p2
        rio_imp_l = l.total_alertas_rio
        rio_ate_l = l.total_atencao_rio

        ef_dbo_obj = l.eficiencia_por_parametro.get('DBO5,20')
        ef_dbo_l = sanitizar_float(ef_dbo_obj.eficiencia_percentual) if ef_dbo_obj else None

        resumo_campanhas.append({
            'codigo_laudo': l.codigo_laudo,
            'campanha_mes': l.campanha_mes,
            'data_coleta': l.data_coleta.strftime('%d/%m/%Y'),
            'laboratorio': l.laboratorio or 'Laboratório Acreditado',
            'conformes': conf_l,
            'nao_conformes': nconf_l,
            'alertas_rio': rio_imp_l,
            'atencao_rio': rio_ate_l,
            'eficiencia_dbo': ef_dbo_l,
            'selecionada': l.codigo_laudo in codigos_filtrados,
        })

        if l.codigo_laudo not in codigos_filtrados:
            continue

        total_medicoes_p2 += len(medicoes_p2)
        total_conformes_p2 += conf_l
        total_nao_conformes_p2 += nconf_l
        total_informativos_p2 += info_l
        total_sem_dados_p2 += sem_dados_l
        total_alertas_rio += rio_imp_l
        total_atencao_rio += rio_ate_l

        for m in l.alertas_p2:
            if m.ponto_coleta == 'P2':
                contagem_violacoes_param[m.parametro] = contagem_violacoes_param.get(m.parametro, 0) + 1
                alertas_p2.append({
                    'codigo_laudo': l.codigo_laudo,
                    'campanha_mes': l.campanha_mes,
                    'parametro': m.parametro,
                    'valor_texto': m.valor_texto or str(m.valor_medido),
                    'valor_medido': m.valor_medido,
                    'unidade': m.unidade,
                    'norma_violada': m.norma_violada or 'Norma aplicável',
                    'alerta': m.alerta or 'Parâmetro fora do limite legal.',
                })

        for imp in impactos_l:
            if imp['status_rio'] in ('Alerta de Impacto', 'Atenção'):
                investigacoes_rio.append({
                    'codigo_laudo': l.codigo_laudo,
                    'campanha_mes': l.campanha_mes,
                    **imp,
                })

        for e in l.eficiencias:
            ef_val = sanitizar_float(e.eficiencia_percentual)
            if e.parametro in ef_valores_por_param and ef_val is not None:
                ef_valores_por_param[e.parametro].append(ef_val)

    total_avaliadas_p2 = total_conformes_p2 + total_nao_conformes_p2
    taxa_conformidade_pct = round((total_conformes_p2 / total_avaliadas_p2) * 100.0, 1) if total_avaliadas_p2 > 0 else None

    def media_arredondada(valores):
        validos = [v for v in valores if sanitizar_float(v) is not None]
        return round(sum(validos) / len(validos), 1) if validos else None

    # As séries temporais mantêm todas as campanhas em ordem cronológica, mesmo com filtro ativo
    meses_labels = gerar_rotulos_campanhas(todos_laudos)
    series_eficiencia = {p: [] for p in params_eficiencia}
    for l in todos_laudos:
        ef_map = l.eficiencia_por_parametro
        for p_nome in series_eficiencia:
            ef_item = ef_map.get(p_nome)
            series_eficiencia[p_nome].append(
                sanitizar_float(ef_item.eficiencia_percentual) if ef_item else None
            )

    if campanha_selecionada == 'todas':
        laudo_rio_ref = next(
            (l for l in reversed(laudos_filtrados) if l.impactos_rio),
            laudos_filtrados[-1],
        )
    else:
        laudo_rio_ref = laudos_filtrados[-1]
    impactos_ref = laudo_rio_ref.impactos_rio
    rio_comparativo = {
        'codigo_laudo': laudo_rio_ref.codigo_laudo,
        'campanha_mes': laudo_rio_ref.campanha_mes,
        'parametros': [i['parametro'] for i in impactos_ref],
        'montante_p3': [i['montante_p3'] for i in impactos_ref],
        'jusante_p4': [i['jusante_p4'] for i in impactos_ref],
        'limites_max': [i['limite_max_classe2'] for i in impactos_ref],
        'limites_min': [i['limite_min_classe2'] for i in impactos_ref],
        'unidades': [i['unidade'] for i in impactos_ref],
        'status': [i['status_rio'] for i in impactos_ref],
    }

    regra_param_sel = LimiteLegal.buscar_por_nome(parametro_selecionado, mapa_busca=mapa_regras) if parametro_selecionado else None
    valores_p2_serie = []
    unidade_param_sel = regra_param_sel.unidade if regra_param_sel else ''

    for l in todos_laudos:
        m_p2 = l.p2_por_parametro.get(parametro_selecionado)
        valores_p2_serie.append(sanitizar_float(m_p2.valor_medido) if m_p2 else None)
        if not unidade_param_sel and m_p2:
            unidade_param_sel = m_p2.unidade

    tem_limite_p2 = bool(regra_param_sel and not regra_param_sel.apenas_monitoramento_p2)
    evolucao_parametro_p2 = {
        'parametro': parametro_selecionado,
        'unidade': unidade_param_sel,
        'meses': meses_labels,
        'valores_p2': valores_p2_serie,
        'limite_max_restritivo': regra_param_sel.limite_max_restritivo if tem_limite_p2 else None,
        'limite_min_restritivo': regra_param_sel.limite_min_restritivo if tem_limite_p2 else None,
        'limite_max_estrito': regra_param_sel.limite_max_estrito if tem_limite_p2 else False,
        'norma_restritiva': regra_param_sel.norma_mais_restritiva if regra_param_sel else 'Monitoramento',
    }

    ranking_ordenado = sorted(contagem_violacoes_param.items(), key=lambda x: (-x[1], x[0]))

    alertas_p2.reverse()
    investigacoes_rio.reverse()
    resumo_campanhas.reverse()

    rosca_labels = ['Conforme', 'Não Conforme', 'Informativo']
    rosca_valores = [total_conformes_p2, total_nao_conformes_p2, total_informativos_p2]
    if total_sem_dados_p2 > 0:
        rosca_labels.append('Sem Dados')
        rosca_valores.append(total_sem_dados_p2)

    return {
        'possui_dados': True,
        'filtros': {
            'campanhas_disponiveis': list(reversed(campanhas_disponiveis)),
            'parametros_p2_disponiveis': parametros_p2_disponiveis,
            'campanha_selecionada': campanha_selecionada,
            'parametro_selecionado': parametro_selecionado,
        },
        'kpis': {
            'total_campanhas': len(laudos_filtrados),
            'total_medicoes_p2': total_medicoes_p2,
            'total_avaliadas_p2': total_avaliadas_p2,
            'total_conformes_p2': total_conformes_p2,
            'total_nao_conformes_p2': total_nao_conformes_p2,
            'total_informativos_p2': total_informativos_p2,
            'total_sem_dados_p2': total_sem_dados_p2,
            'taxa_conformidade_pct': taxa_conformidade_pct,
            'total_alertas_rio': total_alertas_rio,
            'total_atencao_rio': total_atencao_rio,
            'eficiencia_media_dbo': media_arredondada(ef_valores_por_param['DBO5,20']),
            'eficiencia_media_dqo': media_arredondada(ef_valores_por_param['DQO']),
            'eficiencia_media_sst': media_arredondada(ef_valores_por_param['Sólidos Suspensos Totais']),
        },
        'graficos': {
            'conformidade_rosca': {
                'labels': rosca_labels,
                'valores': rosca_valores,
            },
            'eficiencia_temporal': {
                'meses': meses_labels,
                'series': series_eficiencia,
                'meta_dbo': 60.0,
            },
            'rio_comparativo': rio_comparativo,
            'evolucao_parametro_p2': evolucao_parametro_p2,
            'nao_conformidades_por_parametro': {
                'parametros': [item[0] for item in ranking_ordenado],
                'contagens': [item[1] for item in ranking_ordenado],
            },
        },
        'alertas_p2': alertas_p2,
        'investigacoes_rio': investigacoes_rio,
        'resumo_campanhas': resumo_campanhas,
    }


def excluir_laudo(codigo_laudo: str) -> bool:
    """Remove uma campanha específica da sessão atual em memória e invalida caches dependentes."""
    with _SESSOES_LOCK:
        store = _obter_armazenamento_sessao(criar=False)
        if not store:
            return False
        removido = store.pop(codigo_laudo, None) is not None
    if removido:
        _notificar_alteracao_laudos([codigo_laudo])
    return removido


def limpar_todos_laudos() -> int:
    """Limpa todas as campanhas carregadas na sessão atual em memória e invalida caches dependentes."""
    with _SESSOES_LOCK:
        store = _obter_armazenamento_sessao(criar=False)
        if not store:
            return 0
        total = len(store)
        store.clear()
    if total > 0:
        _notificar_alteracao_laudos(None)
    return total
