from datetime import datetime, timezone
from functools import wraps
from html import escape
import logging
import re
from urllib.parse import urlparse
from flask import abort, current_app, jsonify, redirect, request, session, url_for
from flask_login import current_user, login_user, logout_user
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash
from app import db
from app.email_alerts import enviar_email_transacional
from app.models import Usuario
from app.utils import ler_int_env, obter_logger


_LOGGER = logging.getLogger(__name__)
_REGEX_EMAIL = re.compile(r'^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}$')
_REGEX_CONTROLE = re.compile(r'[\x00-\x1f\x7f]+')
_REGEX_ESPACOS = re.compile(r'\s+')
_REGEX_LETRA = re.compile(r'[A-Za-zÀ-ÿ]')
_REGEX_DIGITO = re.compile(r'\d')

_SALT_REDEFINICAO_SENHA = 'fluens-redefinicao-senha-v1'
_EXPIRACAO_TOKEN_PADRAO = 1800  # 30 minutos
_HASH_DUMMY_TIMING = generate_password_hash('fluens-timing-dummy-secret-2026')


class ErroAutenticacao(Exception):
    """Erro de negócio controlado na camada de autenticação com código HTTP associado."""

    def __init__(self, mensagem: str, status_code: int = 400):
        super().__init__(mensagem)
        self.mensagem = mensagem
        self.status_code = status_code


def _agora_utc_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def normalizar_email(email: str) -> str:
    if not isinstance(email, str):
        raise ErroAutenticacao("Informe um endereço de e-mail válido.", status_code=400)
    bruto = email.strip().lower()
    if not bruto or len(bruto) > 254 or _REGEX_CONTROLE.search(bruto) or not _REGEX_EMAIL.match(bruto):
        raise ErroAutenticacao("Informe um endereço de e-mail válido.", status_code=400)
    return bruto


def validar_nome_usuario(nome: str) -> str:
    if not isinstance(nome, str):
        raise ErroAutenticacao("O nome deve ser um texto válido.", status_code=400)
    bruto = _REGEX_ESPACOS.sub(' ', nome).strip()
    if _REGEX_CONTROLE.search(bruto):
        raise ErroAutenticacao("O nome contém caracteres inválidos.", status_code=400)
    if len(bruto) < 2 or len(bruto) > 120:
        raise ErroAutenticacao("O nome deve ter entre 2 e 120 caracteres.", status_code=400)
    return bruto


def validar_forca_senha(senha: str, confirmar_senha: str | None = None) -> str:
    """Exige mínimo de 8 caracteres, ao menos uma letra e um número, com teto de 128 caracteres contra DoS de hash."""
    if not isinstance(senha, str) or len(senha) < 8:
        raise ErroAutenticacao("A senha deve ter no mínimo 8 caracteres.", status_code=400)
    if len(senha) > 128:
        raise ErroAutenticacao("A senha deve ter no máximo 128 caracteres.", status_code=400)
    if not _REGEX_LETRA.search(senha) or not _REGEX_DIGITO.search(senha):
        raise ErroAutenticacao("A senha deve conter pelo menos uma letra e um número.", status_code=400)
    if confirmar_senha is not None and senha != confirmar_senha:
        raise ErroAutenticacao("A confirmação de senha não confere.", status_code=400)
    return senha


def url_destino_segura(destino: str | None, padrao: str = '/') -> str:
    """Impede Open Redirect e CRLF aceitando apenas caminhos relativos internos com uma única barra."""
    if not isinstance(destino, str):
        return padrao
    candidato = destino.strip()
    if (
        not candidato
        or not candidato.startswith('/')
        or candidato.startswith('//')
        or '\\' in candidato
        or _REGEX_CONTROLE.search(candidato)
    ):
        return padrao
    analisado = urlparse(candidato)
    if analisado.scheme or analisado.netloc:
        return padrao
    return candidato


def obter_ip_cliente() -> str:
    return (request.remote_addr or '127.0.0.1').strip()


def carregar_usuario_por_token_id(user_token_id: str) -> Usuario | None:
    """Carrega o usuário validando existência, status ativo e versão do token de sessão."""
    if not user_token_id or ':' not in str(user_token_id):
        return None
    parte_id, parte_versao = str(user_token_id).split(':', 1)
    try:
        user_id = int(parte_id)
        versao = int(parte_versao)
    except ValueError:
        return None

    usuario = db.session.get(Usuario, user_id)
    if not usuario or not usuario.ativo or usuario.token_versao != versao:
        return None
    return usuario


def registrar_usuario(
    nome: str,
    email: str,
    senha: str,
    confirmar_senha: str | None = None,
) -> Usuario:
    """Cria uma nova conta comum (papel='usuario') com senha criptografada e e-mail único."""
    nome_limpo = validar_nome_usuario(nome)
    email_limpo = normalizar_email(email)
    senha_valida = validar_forca_senha(senha, confirmar_senha=confirmar_senha)

    if Usuario.query.filter_by(email=email_limpo).first() is not None:
        raise ErroAutenticacao("Já existe uma conta cadastrada com este e-mail.", status_code=409)

    usuario = Usuario(
        nome=nome_limpo,
        email=email_limpo,
        papel='usuario',
        ativo=True,
        token_versao=1,
    )
    usuario.definir_senha(senha_valida, invalidar_sessoes=False)

    try:
        db.session.add(usuario)
        db.session.commit()
        return usuario
    except IntegrityError as exc:
        db.session.rollback()
        raise ErroAutenticacao("Já existe uma conta cadastrada com este e-mail.", status_code=409) from exc
    except Exception:
        db.session.rollback()
        raise


def autenticar_usuario(email: str, senha: str) -> Usuario:
    """
    Valida credenciais com mitigação de timing attack (executa check_password_hash
    mesmo quando o e-mail não existe) e rejeita contas desativadas.
    """
    if not isinstance(email, str) or not isinstance(senha, str):
        raise ErroAutenticacao("E-mail ou senha inválidos.", status_code=401)
    email_raw = email.strip().lower()
    if not email_raw or len(email_raw) > 254 or not senha or len(senha) > 128:
        raise ErroAutenticacao("E-mail ou senha inválidos.", status_code=401)

    usuario = Usuario.query.filter_by(email=email_raw).first()
    if usuario is None:
        check_password_hash(_HASH_DUMMY_TIMING, senha)
        raise ErroAutenticacao("E-mail ou senha inválidos.", status_code=401)

    if not usuario.verificar_senha(senha):
        raise ErroAutenticacao("E-mail ou senha inválidos.", status_code=401)

    if not usuario.ativo:
        raise ErroAutenticacao("Esta conta está desativada. Procure o administrador.", status_code=403)

    try:
        usuario.ultimo_login_em = _agora_utc_naive()
        db.session.commit()
    except Exception:
        db.session.rollback()
        obter_logger(_LOGGER).exception("Falha ao registrar ultimo_login_em para %s.", usuario.email)

    return usuario


def _limpar_dados_memoria_sessao() -> None:
    from app.ia_service import limpar_historico_chat
    from app.services import limpar_todos_laudos

    try:
        limpar_todos_laudos()
    except Exception:
        obter_logger(_LOGGER).exception("Falha ao limpar laudos da sessão em memória.")

    try:
        limpar_historico_chat(todos=False)
    except Exception:
        obter_logger(_LOGGER).exception("Falha ao limpar histórico de IA da sessão em memória.")


def iniciar_sessao_usuario(usuario: Usuario, lembrar: bool = False) -> None:
    """Inicia a sessão no Flask-Login, limpa resíduos da sessão anterior e rotaciona sid e CSRF."""
    # Desembrulha LocalProxy (current_user) para evitar autorreferência em g._login_user
    alvo = usuario._get_current_object() if hasattr(usuario, '_get_current_object') else usuario
    if current_user.is_authenticated and getattr(current_user, 'id', None) != alvo.id:
        _limpar_dados_memoria_sessao()
    session.pop('sid', None)
    session.pop('csrf_token', None)
    login_user(alvo, remember=bool(lembrar))
    session.permanent = True


def encerrar_sessao_usuario() -> None:
    """Limpa os dados temporários em memória da sessão atual (laudos e chat IA) e encerra o login."""
    _limpar_dados_memoria_sessao()
    logout_user()
    session.pop('sid', None)
    session.pop('csrf_token', None)


def _obter_serializador_redefinicao() -> URLSafeTimedSerializer:
    secret = current_app.config['SECRET_KEY']
    return URLSafeTimedSerializer(secret_key=secret, salt=_SALT_REDEFINICAO_SENHA)


def _obter_expiracao_token_segundos() -> int:
    return ler_int_env('AUTH_RESET_TOKEN_EXPIRACAO', _EXPIRACAO_TOKEN_PADRAO, minimo=300, maximo=86400)


def gerar_token_redefinicao(usuario: Usuario) -> str:
    """Gera token assinado e temporário vinculado à versão atual de senha do usuário."""
    serializador = _obter_serializador_redefinicao()
    return serializador.dumps({'uid': usuario.id, 'v': usuario.token_versao})


def validar_token_redefinicao(token: str) -> Usuario:
    """Valida assinatura, expiração e uso único (via token_versao) do token de redefinição."""
    token_limpo = str(token or '').strip()
    if not token_limpo:
        raise ErroAutenticacao("Token de recuperação inválido ou expirado.", status_code=400)

    serializador = _obter_serializador_redefinicao()
    try:
        dados = serializador.loads(token_limpo, max_age=_obter_expiracao_token_segundos())
    except (SignatureExpired, BadSignature) as exc:
        raise ErroAutenticacao("Token de recuperação inválido ou expirado.", status_code=400) from exc

    uid = dados.get('uid') if isinstance(dados, dict) else None
    versao = dados.get('v') if isinstance(dados, dict) else None
    if not isinstance(uid, int) or not isinstance(versao, int):
        raise ErroAutenticacao("Token de recuperação inválido ou expirado.", status_code=400)

    usuario = db.session.get(Usuario, uid)
    if not usuario or not usuario.ativo or usuario.token_versao != versao:
        raise ErroAutenticacao("Token de recuperação inválido ou expirado.", status_code=400)

    return usuario


def solicitar_redefinicao_senha(email: str, construir_url_redefinicao) -> dict:
    """
    Inicia o fluxo 'Esqueci minha senha' sem revelar se o e-mail existe na base.
    Reutiliza o provedor de e-mail do projeto (SMTP, Resend, Brevo ou Modo Simulação).
    """
    email_limpo = normalizar_email(email)
    mensagem_generica = "Se o e-mail estiver cadastrado, você receberá as instruções para redefinir sua senha."

    usuario = Usuario.query.filter_by(email=email_limpo, ativo=True).first()
    if usuario is None:
        return {'enviado': False, 'mensagem': mensagem_generica}

    token = gerar_token_redefinicao(usuario)
    url_reset = construir_url_redefinicao(token)
    minutos = max(1, _obter_expiracao_token_segundos() // 60)

    nome_seguro = escape(usuario.nome)
    url_segura = escape(url_reset)
    assunto = "[Fluens] Redefinição de senha"
    html = (
        "<div style='font-family:Inter,Arial,sans-serif;color:#0f172a;max-width:560px;margin:0 auto;padding:24px;'>"
        "<h2 style='color:#0284C7;margin:0 0 12px;'>Fluens - Redefinição de senha</h2>"
        f"<p>Olá, {nome_seguro}.</p>"
        "<p>Recebemos uma solicitação para redefinir a senha da sua conta no Fluens.</p>"
        f"<p style='margin:20px 0;'><a href='{url_segura}' "
        "style='background:#0284C7;color:#ffffff;padding:10px 18px;border-radius:7px;"
        "text-decoration:none;font-weight:600;display:inline-block;'>Redefinir senha</a></p>"
        f"<p style='font-size:12px;color:#64748b;'>Este link expira em {minutos} minutos. "
        "Se você não fez esta solicitação, ignore este e-mail.</p>"
        "</div>"
    )
    texto = (
        f"Fluens - Redefinição de senha\n\n"
        f"Olá, {usuario.nome}.\n"
        f"Acesse o link abaixo para definir uma nova senha (expira em {minutos} minutos):\n"
        f"{url_reset}\n\n"
        "Se você não solicitou a troca, ignore esta mensagem."
    )

    try:
        despacho = enviar_email_transacional(usuario.email, assunto, html, texto)
        return {
            'enviado': True,
            'modo': despacho['modo'],
            'mensagem': mensagem_generica,
        }
    except Exception:
        obter_logger(_LOGGER).exception("Erro ao enviar e-mail de redefinição para %s.", usuario.email)
        return {'enviado': False, 'mensagem': mensagem_generica}


def redefinir_senha_por_token(token: str, nova_senha: str, confirmar_senha: str | None = None) -> Usuario:
    """Redefine a senha via token válido e incrementa token_versao para invalidar o token e sessões antigas."""
    usuario = validar_token_redefinicao(token)
    senha_valida = validar_forca_senha(nova_senha, confirmar_senha=confirmar_senha)
    usuario.definir_senha(senha_valida, invalidar_sessoes=True)

    try:
        db.session.commit()
        return usuario
    except Exception:
        db.session.rollback()
        raise


def alterar_senha_usuario(
    usuario: Usuario,
    senha_atual: str,
    nova_senha: str,
    confirmar_senha: str | None = None,
) -> Usuario:
    """Altera a senha do usuário autenticado e rotaciona token_versao para encerrar outras sessões."""
    if not isinstance(senha_atual, str) or not senha_atual or len(senha_atual) > 128:
        raise ErroAutenticacao("A senha atual informada está incorreta.", status_code=400)
    if not usuario.verificar_senha(senha_atual):
        raise ErroAutenticacao("A senha atual informada está incorreta.", status_code=400)
    if senha_atual == nova_senha:
        raise ErroAutenticacao("A nova senha deve ser diferente da senha atual.", status_code=400)

    senha_valida = validar_forca_senha(nova_senha, confirmar_senha=confirmar_senha)
    usuario.definir_senha(senha_valida, invalidar_sessoes=True)

    try:
        db.session.commit()
        return usuario
    except Exception:
        db.session.rollback()
        raise


def primeira_rota_permitida(usuario: Usuario) -> str:
    """Retorna o primeiro caminho interno ao qual o usuário possui permissão para evitar 403 pós-login."""
    ordem_paginas = (
        ('excel', '/'),
        ('pdf', '/importar-pdf'),
        ('dashboard', '/dashboard'),
        ('tendencias', '/tendencias'),
        ('ia', '/assistente-ia'),
    )
    for permissao, caminho in ordem_paginas:
        if usuario.tem_permissao(permissao):
            return caminho
    return '/'


def destino_permitido_para_usuario(usuario: Usuario, destino: str | None) -> str:
    """Garante que o redirecionamento pós-login aponte para uma rota que o usuário realmente pode acessar."""
    caminho_seguro = url_destino_segura(destino, padrao='/')
    path = urlparse(caminho_seguro).path or '/'

    if path.startswith('/admin'):
        return caminho_seguro if usuario.eh_admin else primeira_rota_permitida(usuario)

    regras_prefixo = (
        ('/importar-pdf', ('pdf',)),
        ('/dashboard', ('dashboard',)),
        ('/tendencias', ('tendencias',)),
        ('/assistente-ia', ('ia',)),
        ('/relatorio', ('excel', 'pdf', 'dashboard')),
    )
    if path == '/':
        return '/' if usuario.tem_permissao('excel') else primeira_rota_permitida(usuario)

    for prefixo, permissoes in regras_prefixo:
        if path == prefixo or path.startswith(prefixo + '/'):
            if any(usuario.tem_permissao(p) for p in permissoes):
                return caminho_seguro
            return primeira_rota_permitida(usuario)

    return caminho_seguro


def admin_required(func):
    """Decorator para proteger rotas administrativas (exige usuário autenticado com papel='admin')."""
    @wraps(func)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            if request.path.startswith('/api/'):
                return jsonify({'erro': 'Autenticação necessária para acessar este recurso.'}), 401
            proximo = url_destino_segura(request.full_path.rstrip('?'), padrao='/')
            return redirect(url_for('auth.login', next=proximo))
        if not getattr(current_user, 'eh_admin', False):
            abort(403)
        return func(*args, **kwargs)
    return wrapper
