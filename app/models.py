from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
import json
import math
import re
import threading
import unicodedata
from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash
from app import db


_MAPA_CHARS_NORM = str.maketrans({
    "₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4",
    "₅": "5", "₆": "6", "₇": "7", "₈": "8", "₉": "9",
    "⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4",
    "⁵": "5", "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9",
    "⁺": "+", "⁻": "-", "−": "-", "–": "-",
})
_REGEX_PONTO_CODIGO = re.compile(r"(?<![a-z0-9])(?:p[-_\s]?|ponto[-_\s]*)([1-4])(?![a-z0-9])")
_REGEX_SUFIXO_UNIDADE = re.compile(r"\s*\((?:mg/l|ml/l|u\.?ph|°c|ºc|unt|%)\)\s*$")

_CACHE_REF_LOCK = threading.RLock()
_CACHE_MAPA_PONTOS: dict[str, str] | None = None
_CACHE_REGEX_PONTOS: tuple[tuple[re.Pattern, str], ...] | None = None
_CACHE_TODOS_LIMITES: tuple | None = None
_CACHE_MAPA_LIMITES: dict[str, object] | None = None
_CACHE_PARAMS_EFICIENCIA: tuple[str, ...] | None = None


def sanitizar_float(valor) -> float | None:
    """Converte o valor para float finito ou retorna None para None, bool, NaN e Inf."""
    if valor is None or isinstance(valor, bool):
        return None
    if isinstance(valor, (int, float)):
        num = float(valor)
        return num if math.isfinite(num) else None
    try:
        num = float(valor)
        return num if math.isfinite(num) else None
    except (TypeError, ValueError):
        return None


@lru_cache(maxsize=4096)
def _normalizar_texto_str(texto_str: str) -> str:
    t = texto_str.translate(_MAPA_CHARS_NORM).strip().lower()
    if not t:
        return ""
    if not t.isascii():
        t = unicodedata.normalize("NFKD", t)
        t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(t.split())


def normalizar_texto(texto: str) -> str:
    """
    Padroniza strings de parâmetros e rótulos para comparação no banco.
    Converte subscritos (DBO5,20), sobrescritos (Cr6+), íons (CN-, F-),
    remove acentos, espaços extras e passa tudo para minúsculo.
    """
    if texto is None:
        return ""
    if isinstance(texto, str):
        return _normalizar_texto_str(texto) if texto else ""
    if isinstance(texto, float) and not math.isfinite(texto):
        return ""
    return _normalizar_texto_str(str(texto))


def invalidar_cache_referencia() -> None:
    global _CACHE_MAPA_PONTOS, _CACHE_REGEX_PONTOS
    global _CACHE_TODOS_LIMITES, _CACHE_MAPA_LIMITES, _CACHE_PARAMS_EFICIENCIA
    with _CACHE_REF_LOCK:
        _CACHE_MAPA_PONTOS = None
        _CACHE_REGEX_PONTOS = None
        _CACHE_TODOS_LIMITES = None
        _CACHE_MAPA_LIMITES = None
        _CACHE_PARAMS_EFICIENCIA = None


def _avaliar_p2_regra(regra, valor_medido: float, eficiencia_pct: float = None) -> dict:
    """Implementação compartilhada da regra da norma mais restritiva em P2."""
    if regra.apenas_monitoramento_p2:
        return {
            "status_conformidade": "Informativo",
            "em_conformidade": None,
            "norma_violada": None,
            "alerta": None,
        }

    valor_float = sanitizar_float(valor_medido)
    if valor_float is None:
        return {
            "status_conformidade": "Sem Dados",
            "em_conformidade": None,
            "norma_violada": None,
            "alerta": "Valor medido não informado.",
        }

    # Concentrações físicas negativas (sem limite mínimo legal, exceto temperatura) são dados inválidos
    param_norm = getattr(regra, "parametro_norm", None) or normalizar_texto(regra.parametro)
    if (
        valor_float < 0
        and regra.limite_min_conama430 is None
        and regra.limite_min_decreto8468 is None
        and param_norm != "temperatura"
    ):
        return {
            "status_conformidade": "Sem Dados",
            "em_conformidade": None,
            "norma_violada": None,
            "alerta": f"Valor negativo inválido ({valor_float} {regra.unidade}) informado para {regra.parametro}.",
        }

    violacoes = []
    detalhes = []

    atende_conama = True
    if regra.limite_min_conama430 is not None and valor_float < regra.limite_min_conama430:
        atende_conama = False
        violacoes.append("CONAMA 430/2011")
        detalhes.append(f"abaixo do mínimo de {regra.limite_min_conama430} {regra.unidade} (CONAMA 430/2011 Art. 16)")

    estrito_conama = getattr(regra, "_estrito_conama", None)
    if estrito_conama is None:
        estrito_conama = (regra.texto_conama430 or "").strip().startswith("<")

    if regra.limite_max_conama430 is not None:
        excede_conama = valor_float >= regra.limite_max_conama430 if estrito_conama else valor_float > regra.limite_max_conama430
        if excede_conama:
            atende_conama = False
            if "CONAMA 430/2011" not in violacoes:
                violacoes.append("CONAMA 430/2011")
            if estrito_conama:
                detalhes.append(f"igual ou acima do limite de {regra.limite_max_conama430} {regra.unidade} (CONAMA 430/2011 Art. 16)")
            else:
                detalhes.append(f"acima do limite máximo de {regra.limite_max_conama430} {regra.unidade} (CONAMA 430/2011 Art. 16)")

    ef_val = sanitizar_float(eficiencia_pct)
    if regra.eficiencia_minima_pct is not None and ef_val is not None:
        if ef_val < regra.eficiencia_minima_pct:
            atende_conama = False
            if "CONAMA 430/2011" not in violacoes:
                violacoes.append("CONAMA 430/2011")
            detalhes.append(f"eficiência ({ef_val:.1f}%) abaixo do mínimo de {regra.eficiencia_minima_pct:.0f}%")

    if regra.limite_min_decreto8468 is not None and valor_float < regra.limite_min_decreto8468:
        violacoes.append("Decreto Estadual 8.468/1976")
        detalhes.append(f"abaixo do mínimo de {regra.limite_min_decreto8468} {regra.unidade} (Decreto 8.468/1976 Art. 18)")

    estrito_decreto = getattr(regra, "_estrito_decreto", None)
    if estrito_decreto is None:
        estrito_decreto = (regra.texto_decreto8468 or "").strip().startswith("<")

    if regra.limite_max_decreto8468 is not None:
        excede_decreto = valor_float >= regra.limite_max_decreto8468 if estrito_decreto else valor_float > regra.limite_max_decreto8468
        if excede_decreto:
            if "Decreto Estadual 8.468/1976" not in violacoes:
                violacoes.append("Decreto Estadual 8.468/1976")
            if atende_conama and regra.limite_max_conama430 is not None:
                op_conama = "<" if estrito_conama else "<="
                op_decreto = "<" if estrito_decreto else "<="
                detalhes.append(
                    f"atende à federal CONAMA 430/2011 ({op_conama} {regra.limite_max_conama430} {regra.unidade}), "
                    f"mas ultrapassa o Decreto Estadual 8.468/1976 ({op_decreto} {regra.limite_max_decreto8468} {regra.unidade})"
                )
            elif estrito_decreto:
                detalhes.append(f"igual ou acima do limite de {regra.limite_max_decreto8468} {regra.unidade} (Decreto 8.468/1976 Art. 18)")
            else:
                detalhes.append(f"acima do limite máximo de {regra.limite_max_decreto8468} {regra.unidade} (Decreto 8.468/1976 Art. 18)")

    if not violacoes:
        return {
            "status_conformidade": "Conforme",
            "em_conformidade": True,
            "norma_violada": None,
            "alerta": None,
        }

    alerta_msg = f"{regra.parametro} ({valor_float} {regra.unidade} em P2): " + "; ".join(detalhes) + "."
    return {
        "status_conformidade": "Não Conforme",
        "em_conformidade": False,
        "norma_violada": " e ".join(violacoes),
        "alerta": alerta_msg,
    }


def _avaliar_eficiencia_regra(regra, valor_p1: float, valor_p2: float) -> dict:
    """Calcula a remoção percentual da ETE com arredondamento técnico ROUND_HALF_UP."""
    v1 = sanitizar_float(valor_p1)
    v2 = sanitizar_float(valor_p2)
    if v1 is None or v2 is None or v1 <= 0 or v2 < 0:
        return {
            "eficiencia_pct": None,
            "avaliacao": "Sem Dados",
            "atingiu_meta": None,
        }

    d1 = Decimal(str(v1))
    d2 = Decimal(str(v2))
    bruto = ((d1 - d2) / d1) * Decimal("100")
    eficiencia = float(bruto.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))

    if regra.eficiencia_minima_pct is not None:
        atingiu = eficiencia >= regra.eficiencia_minima_pct
        status = f"Conforme (≥ {int(regra.eficiencia_minima_pct)}%)" if atingiu else f"Não Conforme (< {int(regra.eficiencia_minima_pct)}%)"
        return {
            "eficiencia_pct": eficiencia,
            "avaliacao": status,
            "atingiu_meta": atingiu,
        }

    return {
        "eficiencia_pct": eficiencia,
        "avaliacao": "Operacional",
        "atingiu_meta": None,
    }


@dataclass(frozen=True, slots=True)
class LimiteLegalRef:
    """
    Snapshot imutável de um registro de LimiteLegal mantido em cache de memória.
    Elimina consultas repetitivas ao SQLite e sobrecarga do ORM em cada requisição HTTP.
    """
    id: int
    parametro: str
    parametro_norm: str
    simbolo: str | None
    sinonimos: str | None
    categoria: str | None
    unidade: str
    limite_min_conama430: float | None
    limite_max_conama430: float | None
    texto_conama430: str | None
    limite_min_decreto8468: float | None
    limite_max_decreto8468: float | None
    texto_decreto8468: str | None
    limite_min_restritivo: float | None
    limite_max_restritivo: float | None
    norma_mais_restritiva: str | None
    monitorado_no_rio: bool
    limite_min_conama357: float | None
    limite_max_conama357: float | None
    texto_conama357: str | None
    calcula_eficiencia: bool
    eficiencia_minima_pct: float | None
    tipo_avaliacao_eficiencia: str | None
    apenas_monitoramento_p2: bool
    observacao_normativa: str | None
    _estrito_conama: bool
    _estrito_decreto: bool
    limite_max_estrito: bool

    def avaliar_p2(self, valor_medido: float, eficiencia_pct: float = None) -> dict:
        """Avalia o valor medido na saída da ETE contra a norma mais restritiva."""
        return _avaliar_p2_regra(self, valor_medido, eficiencia_pct=eficiencia_pct)

    def avaliar_eficiencia(self, valor_p1: float, valor_p2: float) -> dict:
        """Calcula a eficiência de remoção da ETE ((P1 - P2) / P1) * 100."""
        return _avaliar_eficiencia_regra(self, valor_p1, valor_p2)


class PontoColeta(db.Model):
    """
    Pontos fixos de amostragem do monitoramento mensal:
    P1 (Bruto), P2 (Tratado), P3 (Montante) e P4 (Jusante).
    """
    __tablename__ = 'pontos_coleta'

    id = db.Column(db.Integer, primary_key=True)
    codigo = db.Column(db.String(10), unique=True, nullable=False)
    nome = db.Column(db.String(100), nullable=False)
    matriz = db.Column(db.String(50), nullable=False)
    finalidade = db.Column(db.String(255), nullable=False)
    sinonimos = db.Column(db.String(255), nullable=True)

    @classmethod
    def _garantir_cache_pontos(cls) -> tuple[dict[str, str], tuple[tuple[re.Pattern, str], ...]]:
        """Carrega e mantém em cache o mapa e as regexes pré-compiladas de sinônimos dos pontos P1-P4."""
        global _CACHE_MAPA_PONTOS, _CACHE_REGEX_PONTOS
        if _CACHE_MAPA_PONTOS is not None and _CACHE_REGEX_PONTOS is not None:
            return _CACHE_MAPA_PONTOS, _CACHE_REGEX_PONTOS

        with _CACHE_REF_LOCK:
            if _CACHE_MAPA_PONTOS is not None and _CACHE_REGEX_PONTOS is not None:
                return _CACHE_MAPA_PONTOS, _CACHE_REGEX_PONTOS
            mapa = {}
            for ponto in cls.query.all():
                cod = ponto.codigo.strip().upper()
                mapa[normalizar_texto(cod)] = cod
                mapa[normalizar_texto(ponto.nome)] = cod
                if ponto.sinonimos:
                    for sin in ponto.sinonimos.split("|"):
                        sin_norm = normalizar_texto(sin)
                        if sin_norm:
                            mapa[sin_norm] = cod
            regexes = tuple(
                (re.compile(r"(?<![a-z0-9])" + re.escape(sin_norm) + r"(?![a-z0-9])"), cod)
                for sin_norm, cod in sorted(mapa.items(), key=lambda x: len(x[0]), reverse=True)
                if len(sin_norm) >= 4
            )
            if mapa:
                _CACHE_MAPA_PONTOS = mapa
                _CACHE_REGEX_PONTOS = regexes
            return mapa, regexes

    @classmethod
    def montar_mapa_sinonimos(cls) -> dict:
        """Constrói (com cache em memória) um dicionário normalizado de sinônimos para P1 a P4."""
        mapa, _ = cls._garantir_cache_pontos()
        return mapa

    @classmethod
    def resolver_codigo(cls, texto_ponto: str, mapa_sinonimos: dict = None) -> str | None:
        """Resolve qualquer rótulo ou sinônimo de ponto de coleta para P1, P2, P3 ou P4."""
        t_norm = normalizar_texto(texto_ponto)
        if not t_norm or t_norm in ("nan", "none"):
            return None
        match_cod = _REGEX_PONTO_CODIGO.search(t_norm)
        if match_cod:
            return f"P{match_cod.group(1)}"

        if mapa_sinonimos is None:
            mapa, regexes = cls._garantir_cache_pontos()
        else:
            mapa = mapa_sinonimos
            _, regexes = cls._garantir_cache_pontos() if mapa_sinonimos is _CACHE_MAPA_PONTOS else (mapa_sinonimos, None)

        if t_norm in mapa:
            return mapa[t_norm]
        if t_norm == "entrada":
            return "P1"
        if t_norm == "saida":
            return "P2"

        if regexes is not None:
            for padrao, cod in regexes:
                if padrao.search(t_norm):
                    return cod
        else:
            for sin_norm, cod in sorted(mapa.items(), key=lambda x: len(x[0]), reverse=True):
                if len(sin_norm) >= 4 and re.search(r"(?<![a-z0-9])" + re.escape(sin_norm) + r"(?![a-z0-9])", t_norm):
                    return cod
        return None

    def __repr__(self):
        return f"<PontoColeta {self.codigo}: {self.nome}>"


class Legislacao(db.Model):
    """
    Normas ambientais de referência usadas nos laudos e relatórios
    (CONAMA 430/2011, Decreto SP 8.468/1976 e CONAMA 357/2005).
    """
    __tablename__ = 'legislacoes'

    id = db.Column(db.Integer, primary_key=True)
    codigo = db.Column(db.String(50), unique=True, nullable=False)
    nome = db.Column(db.String(150), nullable=False)
    esfera = db.Column(db.String(50), nullable=False)
    artigo_referencia = db.Column(db.String(50), nullable=True)
    aplicacao = db.Column(db.String(100), nullable=False)
    descricao = db.Column(db.Text, nullable=True)

    def __repr__(self):
        return f"<Legislacao {self.nome}>"


class LimiteLegal(db.Model):
    """
    Cadastro de parâmetros físico-químicos com seus tetos legais no CONAMA 430,
    Decreto SP 8.468 e CONAMA 357 Classe 2, além das metas de eficiência da ETE.
    """
    __tablename__ = 'limites_legais'

    id = db.Column(db.Integer, primary_key=True)
    parametro = db.Column(db.String(100), unique=True, nullable=False)
    simbolo = db.Column(db.String(30), nullable=True)
    sinonimos = db.Column(db.Text, nullable=True)
    categoria = db.Column(db.String(60), nullable=True)
    unidade = db.Column(db.String(30), nullable=False)

    limite_min_conama430 = db.Column(db.Float, nullable=True)
    limite_max_conama430 = db.Column(db.Float, nullable=True)
    texto_conama430 = db.Column(db.String(60), nullable=True)

    limite_min_decreto8468 = db.Column(db.Float, nullable=True)
    limite_max_decreto8468 = db.Column(db.Float, nullable=True)
    texto_decreto8468 = db.Column(db.String(60), nullable=True)

    limite_min_restritivo = db.Column(db.Float, nullable=True)
    limite_max_restritivo = db.Column(db.Float, nullable=True)
    norma_mais_restritiva = db.Column(db.String(100), nullable=True)

    monitorado_no_rio = db.Column(db.Boolean, default=False)
    limite_min_conama357 = db.Column(db.Float, nullable=True)
    limite_max_conama357 = db.Column(db.Float, nullable=True)
    texto_conama357 = db.Column(db.String(60), nullable=True)

    calcula_eficiencia = db.Column(db.Boolean, default=False)
    eficiencia_minima_pct = db.Column(db.Float, nullable=True)
    tipo_avaliacao_eficiencia = db.Column(db.String(50), nullable=True)

    apenas_monitoramento_p2 = db.Column(db.Boolean, default=False)
    observacao_normativa = db.Column(db.Text, nullable=True)

    def _para_snapshot(self) -> LimiteLegalRef:
        """Converte o registro ORM em um snapshot imutável seguro para cache entre requisições."""
        estrito_c = (self.texto_conama430 or "").strip().startswith("<")
        estrito_d = (self.texto_decreto8468 or "").strip().startswith("<")
        lim_max_estrito = bool(
            self.limite_max_restritivo is not None
            and (
                (self.limite_max_conama430 == self.limite_max_restritivo and estrito_c)
                or (self.limite_max_decreto8468 == self.limite_max_restritivo and estrito_d)
            )
        )
        return LimiteLegalRef(
            id=self.id,
            parametro=self.parametro,
            parametro_norm=normalizar_texto(self.parametro),
            simbolo=self.simbolo,
            sinonimos=self.sinonimos,
            categoria=self.categoria,
            unidade=self.unidade,
            limite_min_conama430=self.limite_min_conama430,
            limite_max_conama430=self.limite_max_conama430,
            texto_conama430=self.texto_conama430,
            limite_min_decreto8468=self.limite_min_decreto8468,
            limite_max_decreto8468=self.limite_max_decreto8468,
            texto_decreto8468=self.texto_decreto8468,
            limite_min_restritivo=self.limite_min_restritivo,
            limite_max_restritivo=self.limite_max_restritivo,
            norma_mais_restritiva=self.norma_mais_restritiva,
            monitorado_no_rio=bool(self.monitorado_no_rio),
            limite_min_conama357=self.limite_min_conama357,
            limite_max_conama357=self.limite_max_conama357,
            texto_conama357=self.texto_conama357,
            calcula_eficiencia=bool(self.calcula_eficiencia),
            eficiencia_minima_pct=self.eficiencia_minima_pct,
            tipo_avaliacao_eficiencia=self.tipo_avaliacao_eficiencia,
            apenas_monitoramento_p2=bool(self.apenas_monitoramento_p2),
            observacao_normativa=self.observacao_normativa,
            _estrito_conama=estrito_c,
            _estrito_decreto=estrito_d,
            limite_max_estrito=lim_max_estrito,
        )

    @classmethod
    def _garantir_cache_limites(cls) -> tuple[tuple[LimiteLegalRef, ...], dict[str, LimiteLegalRef], tuple[str, ...]]:
        """Carrega os 22 limites legais uma única vez em memória e constrói os índices O(1)."""
        global _CACHE_TODOS_LIMITES, _CACHE_MAPA_LIMITES, _CACHE_PARAMS_EFICIENCIA
        if (
            _CACHE_TODOS_LIMITES is not None
            and _CACHE_MAPA_LIMITES is not None
            and _CACHE_PARAMS_EFICIENCIA is not None
        ):
            return _CACHE_TODOS_LIMITES, _CACHE_MAPA_LIMITES, _CACHE_PARAMS_EFICIENCIA

        with _CACHE_REF_LOCK:
            if (
                _CACHE_TODOS_LIMITES is not None
                and _CACHE_MAPA_LIMITES is not None
                and _CACHE_PARAMS_EFICIENCIA is not None
            ):
                return _CACHE_TODOS_LIMITES, _CACHE_MAPA_LIMITES, _CACHE_PARAMS_EFICIENCIA

            todos = tuple(item._para_snapshot() for item in cls.query.all())
            mapa: dict[str, LimiteLegalRef] = {}
            for item in todos:
                if item.sinonimos:
                    for s in item.sinonimos.split("|"):
                        s_norm = normalizar_texto(s)
                        if s_norm:
                            mapa.setdefault(s_norm, item)
            for item in todos:
                if item.simbolo:
                    simb_norm = normalizar_texto(item.simbolo)
                    if simb_norm:
                        mapa[simb_norm] = item
            for item in todos:
                mapa[item.parametro_norm] = item

            params_ef = sorted({item.parametro for item in todos if item.calcula_eficiencia})
            for padrao_ef in ("DBO5,20", "DQO", "Sólidos Suspensos Totais"):
                if padrao_ef not in params_ef:
                    params_ef.append(padrao_ef)
            params_ef_tuple = tuple(params_ef)

            if todos:
                _CACHE_TODOS_LIMITES = todos
                _CACHE_MAPA_LIMITES = mapa
                _CACHE_PARAMS_EFICIENCIA = params_ef_tuple
            return todos, mapa, params_ef_tuple

    def avaliar_p2(self, valor_medido: float, eficiencia_pct: float = None) -> dict:
        """
        Avalia o valor medido na saída da ETE contra o CONAMA 430 e o Decreto 8.468.
        Quando as normas divergem para o mesmo parâmetro, prevalece o limite mais rigoroso.
        """
        return _avaliar_p2_regra(self, valor_medido, eficiencia_pct=eficiencia_pct)

    @property
    def limite_max_estrito(self) -> bool:
        """Indica se o limite máximo restritivo é estritamente menor (<), como Temperatura < 40 °C."""
        if self.limite_max_restritivo is None:
            return False
        estrito_c = (
            self.limite_max_conama430 == self.limite_max_restritivo
            and (self.texto_conama430 or "").strip().startswith("<")
        )
        estrito_d = (
            self.limite_max_decreto8468 == self.limite_max_restritivo
            and (self.texto_decreto8468 or "").strip().startswith("<")
        )
        return estrito_c or estrito_d

    def avaliar_eficiencia(self, valor_p1: float, valor_p2: float) -> dict:
        """
        Calcula a remoção percentual da ETE: ((P1 - P2) / P1) * 100.
        Usa arredondamento técnico (ROUND_HALF_UP) e valida contra a meta do parâmetro.
        Rejeita concentrações inválidas (P1 <= 0 ou P2 < 0).
        """
        return _avaliar_eficiencia_regra(self, valor_p1, valor_p2)

    @classmethod
    def listar_todos_cache(cls) -> tuple[LimiteLegalRef, ...]:
        todos, _, _ = cls._garantir_cache_limites()
        return todos

    @classmethod
    def listar_parametros_eficiencia(cls) -> tuple[str, ...]:
        _, _, params_ef = cls._garantir_cache_limites()
        return params_ef

    @classmethod
    def montar_mapa_busca(cls) -> dict[str, LimiteLegalRef]:
        _, mapa, _ = cls._garantir_cache_limites()
        return mapa

    @classmethod
    def buscar_por_nome(cls, nome_parametro: str, mapa_busca: dict = None):
        """
        Encontra o parâmetro no banco comparando o nome digitado,
        seu símbolo químico ou sua lista de sinônimos.
        Aceita um mapa pré-carregado via montar_mapa_busca() para buscas O(1).
        """
        alvo = normalizar_texto(nome_parametro)
        if not alvo:
            return None

        mapa = mapa_busca if mapa_busca is not None else cls.montar_mapa_busca()
        encontrado = mapa.get(alvo)
        if encontrado is not None:
            return encontrado

        # Fallback: remove sufixo de unidade entre parênteses (ex.: 'Temperatura (°C)', 'Ferro Dissolvido (mg/L)')
        sem_unid = _REGEX_SUFIXO_UNIDADE.sub("", alvo).strip()
        if sem_unid and sem_unid != alvo:
            return mapa.get(sem_unid)
        return None

    def __repr__(self):
        return f"<LimiteLegal {self.parametro} ({self.unidade})>"


def _agora_utc_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


PAPEIS_USUARIO = ('usuario', 'admin')

PERMISSOES_DISPONIVEIS = (
    ('excel', 'Relatório de Excel', 'Importação de planilhas .xlsx e emissão de pareceres.'),
    ('pdf', 'Leitor de PDF', 'Extração automática de laudos laboratoriais em PDF.'),
    ('dashboard', 'Dashboard Ambiental', 'KPIs consolidados, filtros dinâmicos e gráficos.'),
    ('tendencias', 'Tendências', 'Regressão histórica, previsões e radar de risco.'),
    ('ia', 'Assistente IA', 'Chat técnico com IA, diagnóstico e narrativa complementar.'),
    ('alertas', 'Alertas por E-mail', 'Pré-visualização e disparo de alertas ambientais.'),
)
CHAVES_PERMISSOES = tuple(item[0] for item in PERMISSOES_DISPONIVEIS)
PERMISSOES_PADRAO = {chave: True for chave in CHAVES_PERMISSOES}


class Usuario(UserMixin, db.Model):
    """
    Conta de acesso ao Fluens. O campo token_versao entra no identificador de sessão
    do Flask-Login e nos tokens de recuperação, invalidando sessões antigas após troca de senha.
    """
    __bind_key__ = 'auth'
    __tablename__ = 'usuarios'
    __table_args__ = (
        db.CheckConstraint("papel IN ('usuario', 'admin')", name='ck_usuarios_papel_valido'),
        db.CheckConstraint('token_versao >= 1', name='ck_usuarios_token_versao_pos'),
    )

    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(254), unique=True, nullable=False, index=True)
    senha_hash = db.Column(db.String(255), nullable=False)
    papel = db.Column(db.String(20), nullable=False, default='usuario', index=True)
    ativo = db.Column(db.Boolean, nullable=False, default=True, index=True)
    token_versao = db.Column(db.Integer, nullable=False, default=1)
    permissoes_json = db.Column(db.Text, nullable=True)
    criado_em = db.Column(db.DateTime, nullable=False, default=_agora_utc_naive)
    atualizado_em = db.Column(db.DateTime, nullable=False, default=_agora_utc_naive, onupdate=_agora_utc_naive)
    ultimo_login_em = db.Column(db.DateTime, nullable=True)

    @property
    def is_active(self) -> bool:
        return bool(self.ativo)

    @property
    def eh_admin(self) -> bool:
        return self.papel == 'admin'

    def get_id(self) -> str:
        return f"{self.id}:{self.token_versao}"

    def definir_senha(self, senha: str, invalidar_sessoes: bool = True) -> None:
        self.senha_hash = generate_password_hash(senha)
        if invalidar_sessoes and self.id is not None:
            self.token_versao = (self.token_versao or 1) + 1

    def verificar_senha(self, senha: str) -> bool:
        if not senha or not self.senha_hash:
            return False
        return check_password_hash(self.senha_hash, senha)

    def obter_permissoes(self) -> dict[str, bool]:
        """Retorna o mapa normalizado de permissões por página (admins sempre possuem acesso total)."""
        if self.eh_admin or not self.permissoes_json:
            return dict(PERMISSOES_PADRAO)
        try:
            bruto = json.loads(self.permissoes_json)
        except (TypeError, ValueError):
            return dict(PERMISSOES_PADRAO)
        if not isinstance(bruto, dict):
            return dict(PERMISSOES_PADRAO)
        return {chave: bool(bruto.get(chave, True)) for chave in CHAVES_PERMISSOES}

    def definir_permissoes(self, permissoes: dict[str, bool]) -> None:
        normalizado = {chave: bool(permissoes.get(chave, False)) for chave in CHAVES_PERMISSOES}
        self.permissoes_json = json.dumps(normalizado, sort_keys=True)

    def tem_permissao(self, chave: str) -> bool:
        if self.eh_admin:
            return True
        return self.obter_permissoes().get(chave, False)

    def para_dict(self) -> dict:
        permissoes = self.obter_permissoes()
        return {
            'id': self.id,
            'nome': self.nome,
            'email': self.email,
            'papel': self.papel,
            'eh_admin': self.eh_admin,
            'ativo': bool(self.ativo),
            'permissoes': permissoes,
            'total_permissoes_ativas': sum(1 for ativo in permissoes.values() if ativo),
            'criado_em': self.criado_em.isoformat() if self.criado_em else None,
            'atualizado_em': self.atualizado_em.isoformat() if self.atualizado_em else None,
            'ultimo_login_em': self.ultimo_login_em.isoformat() if self.ultimo_login_em else None,
        }

    def __repr__(self):
        return f"<Usuario {self.email} ({self.papel})>"


class LogAuditoria(db.Model):
    """
    Registro de auditoria no banco auth.db para rastrear logins, operações ambientais
    e ações administrativas. Guarda snapshot de e-mail e nome para preservar o histórico
    mesmo que a conta seja editada ou removida.
    """
    __bind_key__ = 'auth'
    __tablename__ = 'logs_auditoria'
    __table_args__ = (
        db.CheckConstraint(
            "categoria IN ('auth', 'operacao', 'admin', 'seguranca')",
            name='ck_logs_auditoria_categoria',
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    criado_em = db.Column(db.DateTime, nullable=False, default=_agora_utc_naive, index=True)
    usuario_id = db.Column(
        db.Integer,
        db.ForeignKey('usuarios.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    usuario_email = db.Column(db.String(254), nullable=False, default='sistema', index=True)
    usuario_nome = db.Column(db.String(120), nullable=False, default='Sistema')
    categoria = db.Column(db.String(30), nullable=False, default='operacao', index=True)
    acao = db.Column(db.String(60), nullable=False, index=True)
    detalhes = db.Column(db.String(400), nullable=False, default='')
    ip = db.Column(db.String(64), nullable=False, default='')
    rota = db.Column(db.String(160), nullable=False, default='')

    def para_dict(self) -> dict:
        return {
            'id': self.id,
            'criado_em': f"{self.criado_em.isoformat()}Z" if self.criado_em else None,
            'usuario_id': self.usuario_id,
            'usuario_email': self.usuario_email,
            'usuario_nome': self.usuario_nome,
            'categoria': self.categoria,
            'acao': self.acao,
            'detalhes': self.detalhes,
            'ip': self.ip,
            'rota': self.rota,
        }

    def __repr__(self):
        return f"<LogAuditoria {self.acao} ({self.usuario_email})>"
