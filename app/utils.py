from collections import OrderedDict, deque
import logging
import math
import os
import re
import secrets
import threading
import time
from flask import current_app, has_app_context, has_request_context, session


_TTL_SESSAO_PADRAO = 6 * 3600
_MAX_SESSOES_PADRAO = 100


def obter_logger(logger_padrao: logging.Logger) -> logging.Logger:
    if has_app_context():
        return current_app.logger
    return logger_padrao


def ler_bool_env(nome: str, padrao: bool = False) -> bool:
    bruto = os.environ.get(nome)
    if bruto is None:
        return padrao
    return bruto.strip().lower() in ('1', 'true', 'yes', 'sim', 'on')


def ler_int_env(nome: str, padrao: int, minimo: int = 1, maximo: int = 65535) -> int:
    bruto = os.environ.get(nome)
    if not bruto:
        return padrao
    try:
        valor = int(bruto.strip())
    except ValueError:
        return padrao
    return max(minimo, min(maximo, valor))


def ler_campo(item, nome: str, padrao=None):
    if isinstance(item, dict):
        return item.get(nome, padrao)
    return getattr(item, nome, padrao)


def ler_json_dict(req) -> dict:
    """Retorna o corpo JSON apenas quando for objeto (dict), evitando 500 em payloads tipo lista ou primitivo."""
    bruto = req.get_json(silent=True)
    return bruto if isinstance(bruto, dict) else {}


def sanitizar_slug_arquivo(texto: str, fallback: str = 'laudo') -> str:
    limpo = re.sub(r'[^A-Za-z0-9._-]', '_', str(texto or '')).strip('._')
    return limpo or fallback


def formatar_variacao_numerica(valor) -> str:
    """Formata variações com sinal preservando casas extras para metais-traço (ex.: Hg 0,0002)."""
    if valor is None or isinstance(valor, bool):
        return '--'
    try:
        num = float(valor)
    except (TypeError, ValueError):
        return '--'
    if not math.isfinite(num):
        return '--'
    if num == 0:
        return '+0.00'
    abs_num = abs(num)
    if abs_num < 0.001:
        return f"{num:+.4f}".rstrip('0').rstrip('.')
    if abs_num < 0.01:
        return f"{num:+.3f}"
    return f"{num:+.2f}"


def gerar_rotulos_campanhas(laudos: list) -> list[str]:
    contagem_meses = {}
    for laudo in laudos:
        contagem_meses[laudo.campanha_mes] = contagem_meses.get(laudo.campanha_mes, 0) + 1
    return [
        f"{laudo.campanha_mes} ({laudo.codigo_laudo})"
        if contagem_meses[laudo.campanha_mes] > 1
        else laudo.campanha_mes
        for laudo in laudos
    ]


def obter_id_sessao(criar: bool = True) -> str | None:
    """
    Retorna o identificador criptográfico único da sessão do navegador (ou '__cli__' fora de HTTP).
    Evita compartilhamento indevido de estado entre usuários quando ainda não houve upload.
    """
    if has_request_context():
        sid = session.get('sid')
        if not sid:
            if not criar:
                return None
            sid = secrets.token_hex(16)
            session['sid'] = sid
        return sid
    return '__cli__'


class SessaoStoreLRU:
    """
    Armazenamento em memória isolado por sessão de navegador com trava reentrante,
    limite máximo de sessões ativas (LRU) e expiração automática por inatividade (TTL).
    """

    def __init__(
        self,
        fabrica_estado,
        max_sessoes: int = _MAX_SESSOES_PADRAO,
        ttl_segundos: int = _TTL_SESSAO_PADRAO,
    ):
        self._fabrica_estado = fabrica_estado
        self._max_sessoes = max_sessoes
        self._ttl_segundos = ttl_segundos
        self.lock = threading.RLock()
        self._dados: OrderedDict[str, object] = OrderedDict()
        self._ultimo_acesso: dict[str, float] = {}

    def expurgar_expiradas(self, agora: float | None = None) -> None:
        instante = time.monotonic() if agora is None else agora
        with self.lock:
            expiradas = [
                sid for sid, ts in self._ultimo_acesso.items()
                if (instante - ts) > self._ttl_segundos
            ]
            for sid in expiradas:
                self._dados.pop(sid, None)
                self._ultimo_acesso.pop(sid, None)

    def obter(self, criar: bool = False):
        with self.lock:
            agora = time.monotonic()
            self.expurgar_expiradas(agora)
            sid = obter_id_sessao(criar=criar)
            if not sid:
                return None
            estado = self._dados.get(sid)
            if estado is None:
                if not criar:
                    return None
                estado = self._fabrica_estado()
                self._dados[sid] = estado
                self._ultimo_acesso[sid] = agora
                while len(self._dados) > self._max_sessoes:
                    sid_removido, _ = self._dados.popitem(last=False)
                    self._ultimo_acesso.pop(sid_removido, None)
            else:
                self._dados.move_to_end(sid)
                self._ultimo_acesso[sid] = agora
            return estado

    def remover_sessao(self) -> None:
        with self.lock:
            sid = obter_id_sessao(criar=False)
            if not sid:
                return
            self._dados.pop(sid, None)
            self._ultimo_acesso.pop(sid, None)

    def limpar_tudo(self) -> None:
        with self.lock:
            self._dados.clear()
            self._ultimo_acesso.clear()


class RateLimiterChave:
    """
    Limitador de taxa em memória por janela deslizante para qualquer chave
    (ex.: IP + e-mail em rotas de autenticação), com limite LRU de chaves ativas.
    """

    def __init__(self, max_requisicoes: int, janela_segundos: int = 60, max_chaves: int = 1000):
        self._max_requisicoes = max_requisicoes
        self._janela_segundos = janela_segundos
        self._max_chaves = max_chaves
        self._lock = threading.RLock()
        self._historico: OrderedDict[str, deque] = OrderedDict()

    def _desabilitado(self) -> bool:
        return has_app_context() and not current_app.config.get('RATELIMIT_ENABLED', True)

    def _obter_fila_limpa(self, chave: str, agora: float, criar: bool) -> deque | None:
        corte = agora - self._janela_segundos
        fila = self._historico.get(chave)
        if fila is None:
            if not criar:
                return None
            fila = deque()
            self._historico[chave] = fila
            while len(self._historico) > self._max_chaves:
                self._historico.popitem(last=False)
        else:
            self._historico.move_to_end(chave)

        while fila and fila[0] <= corte:
            fila.popleft()
        return fila

    def excedido(self, chave: str) -> bool:
        if self._desabilitado():
            return False
        agora = time.monotonic()
        with self._lock:
            fila = self._obter_fila_limpa(chave, agora, criar=False)
            return fila is not None and len(fila) >= self._max_requisicoes

    def registrar(self, chave: str) -> None:
        if self._desabilitado():
            return
        agora = time.monotonic()
        with self._lock:
            fila = self._obter_fila_limpa(chave, agora, criar=True)
            fila.append(agora)

    def permitir(self, chave: str) -> bool:
        if self._desabilitado():
            return True
        agora = time.monotonic()
        with self._lock:
            fila = self._obter_fila_limpa(chave, agora, criar=True)
            if len(fila) >= self._max_requisicoes:
                return False
            fila.append(agora)
            return True

    def resetar(self, chave: str) -> None:
        with self._lock:
            self._historico.pop(chave, None)

    def limpar(self) -> None:
        with self._lock:
            self._historico.clear()


class RateLimiterSessao(RateLimiterChave):
    """
    Limitador de taxa em memória isolado por sessão de navegador,
    usado para proteger rotas que consomem APIs externas de IA ou disparos de e-mail.
    """

    def __init__(self, max_requisicoes: int, janela_segundos: int = 60, max_chaves: int = 500):
        super().__init__(max_requisicoes=max_requisicoes, janela_segundos=janela_segundos, max_chaves=max_chaves)

    def permitir(self, escopo: str = 'geral') -> bool:
        if self._desabilitado():
            return True
        sid = obter_id_sessao(criar=True) or '__cli__'
        return super().permitir(f"{escopo}:{sid}")
