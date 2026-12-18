from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from jinja2 import TemplateNotFound
from app.admin_service import registrar_log_auditoria
from app.auth_service import (
    ErroAutenticacao,
    alterar_senha_usuario,
    autenticar_usuario,
    destino_permitido_para_usuario,
    encerrar_sessao_usuario,
    iniciar_sessao_usuario,
    obter_ip_cliente,
    primeira_rota_permitida,
    redefinir_senha_por_token,
    registrar_usuario,
    solicitar_redefinicao_senha,
    url_destino_segura,
    validar_token_redefinicao,
)
from app.utils import RateLimiterChave, ler_json_dict


auth_bp = Blueprint('auth', __name__)

# Limitadores independentes de cookie de sessão para conter força bruta por IP e conta
_login_falhas_limiter = RateLimiterChave(max_requisicoes=10, janela_segundos=300)
_login_ip_limiter = RateLimiterChave(max_requisicoes=30, janela_segundos=300)
_cadastro_ip_limiter = RateLimiterChave(max_requisicoes=5, janela_segundos=600)
_reset_conta_limiter = RateLimiterChave(max_requisicoes=5, janela_segundos=600)
_reset_ip_limiter = RateLimiterChave(max_requisicoes=15, janela_segundos=600)


def limpar_rate_limiters_auth() -> None:
    _login_falhas_limiter.limpar()
    _login_ip_limiter.limpar()
    _cadastro_ip_limiter.limpar()
    _reset_conta_limiter.limpar()
    _reset_ip_limiter.limpar()


def _ler_dados() -> dict:
    if request.is_json:
        return ler_json_dict(request)
    return request.form


def _interpretar_bool(valor) -> bool:
    if isinstance(valor, bool):
        return valor
    return str(valor or '').strip().lower() in ('1', 'true', 'on', 'yes', 'sim')


def _quer_json() -> bool:
    return request.path.startswith('/api/') or request.is_json or (
        request.accept_mimetypes.best == 'application/json'
    )


def _renderizar_tela_ou_json(template_nome: str, contexto: dict, status_code: int = 200):
    """Renderiza o template HTML quando disponível ou responde em JSON enquanto o front-end não existir."""
    if _quer_json():
        return jsonify(contexto), status_code
    try:
        current_app.jinja_env.get_template(template_nome)
    except TemplateNotFound:
        return jsonify(contexto), status_code
    return render_template(template_nome, **contexto), status_code


def _executar_login(dados: dict) -> tuple[dict, int]:
    """Valida limites de força bruta, autentica o usuário e inicia a sessão com suporte a 'Lembrar de mim'."""
    ip = obter_ip_cliente()
    email_raw = dados.get('email')
    senha_raw = dados.get('senha')
    email_chave = email_raw.strip().lower()[:254] if isinstance(email_raw, str) else ''
    lembrar = _interpretar_bool(dados.get('lembrar'))
    destino = url_destino_segura(dados.get('next') or request.args.get('next'), padrao='/')
    chave_falha = f"login:{ip}:{email_chave}"

    if not _login_ip_limiter.permitir(f"login-ip:{ip}") or _login_falhas_limiter.excedido(chave_falha):
        return {
            'sucesso': False,
            'erro': 'Muitas tentativas de login em sequência. Aguarde alguns minutos e tente novamente.',
        }, 429

    try:
        usuario = autenticar_usuario(email=email_raw, senha=senha_raw)
    except ErroAutenticacao as exc:
        _login_falhas_limiter.registrar(chave_falha)
        registrar_log_auditoria(
            acao='login_falha',
            categoria='seguranca',
            detalhes=f"Falha de login ({exc.status_code}): {exc.mensagem}",
            email_fallback=email_chave or 'desconhecido',
            nome_fallback=email_chave or 'Anônimo',
        )
        return {'sucesso': False, 'erro': exc.mensagem}, exc.status_code

    from app.routes import gerar_csrf_token
    _login_falhas_limiter.resetar(chave_falha)
    iniciar_sessao_usuario(usuario, lembrar=lembrar)
    destino = destino_permitido_para_usuario(usuario, destino)
    registrar_log_auditoria(
        acao='login_sucesso',
        categoria='auth',
        detalhes=f"Login realizado (lembrar={'sim' if lembrar else 'não'}).",
        usuario=usuario,
    )
    return {
        'sucesso': True,
        'usuario': usuario.para_dict(),
        'lembrar': lembrar,
        'csrf_token': gerar_csrf_token(),
        'redirect_url': destino,
    }, 200


def _executar_cadastro(dados: dict) -> tuple[dict, int]:
    """Aplica limite por IP, cria conta comum (papel='usuario') e autentica a sessão recém-criada."""
    ip = obter_ip_cliente()
    if not _cadastro_ip_limiter.permitir(f"cadastro-ip:{ip}"):
        return {
            'sucesso': False,
            'erro': 'Muitas tentativas de cadastro em sequência. Aguarde alguns minutos e tente novamente.',
        }, 429

    nome = dados.get('nome', '')
    email = dados.get('email', '')
    senha = dados.get('senha', '')
    confirmar_senha = dados.get('confirmar_senha')

    try:
        usuario = registrar_usuario(
            nome=nome,
            email=email,
            senha=senha,
            confirmar_senha=confirmar_senha,
        )
    except ErroAutenticacao as exc:
        return {'sucesso': False, 'erro': exc.mensagem}, exc.status_code

    from app.routes import gerar_csrf_token
    iniciar_sessao_usuario(usuario, lembrar=False)
    registrar_log_auditoria(
        acao='cadastro',
        categoria='auth',
        detalhes=f"Nova conta criada por autocadastro ({usuario.email}).",
        usuario=usuario,
    )
    return {
        'sucesso': True,
        'usuario': usuario.para_dict(),
        'csrf_token': gerar_csrf_token(),
        'redirect_url': primeira_rota_permitida(usuario),
    }, 201


def _executar_esqueci_senha(dados: dict) -> tuple[dict, int]:
    """Dispara fluxo de recuperação de senha com rate limit por IP/conta e resposta anti-enumeração."""
    ip = obter_ip_cliente()
    email_raw = str(dados.get('email') or '').strip().lower()
    if not _reset_conta_limiter.permitir(f"reset:{ip}:{email_raw}") or not _reset_ip_limiter.permitir(f"reset-ip:{ip}"):
        return {
            'sucesso': False,
            'erro': 'Muitas solicitações de recuperação em sequência. Aguarde alguns minutos.',
        }, 429

    try:
        resultado = solicitar_redefinicao_senha(
            email=email_raw,
            construir_url_redefinicao=lambda tok: url_for('auth.redefinir_senha', token=tok, _external=True),
        )
    except ErroAutenticacao as exc:
        return {'sucesso': False, 'erro': exc.mensagem}, exc.status_code

    registrar_log_auditoria(
        acao='esqueci_senha',
        categoria='auth',
        detalhes="Solicitação de recuperação de senha registrada.",
        email_fallback=email_raw or 'anonimo',
    )
    return {'sucesso': True, 'mensagem': resultado['mensagem']}, 200


def _executar_redefinicao(token: str, dados: dict) -> tuple[dict, int]:
    ip = obter_ip_cliente()
    if not _reset_ip_limiter.permitir(f"redefinir-ip:{ip}"):
        return {
            'sucesso': False,
            'erro': 'Muitas tentativas em sequência. Aguarde alguns minutos e tente novamente.',
        }, 429

    nova_senha = dados.get('nova_senha', '')
    confirmar_senha = dados.get('confirmar_senha')
    try:
        usuario = redefinir_senha_por_token(
            token=token,
            nova_senha=nova_senha,
            confirmar_senha=confirmar_senha,
        )
    except ErroAutenticacao as exc:
        return {'sucesso': False, 'erro': exc.mensagem}, exc.status_code

    registrar_log_auditoria(
        acao='redefinir_senha',
        categoria='auth',
        detalhes="Senha redefinida por link de recuperação.",
        usuario=usuario,
    )
    return {
        'sucesso': True,
        'mensagem': 'Senha redefinida com sucesso. Faça login com a nova senha.',
        'redirect_url': url_for('auth.login'),
    }, 200


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'GET':
        if current_user.is_authenticated and not _quer_json():
            return redirect(destino_permitido_para_usuario(current_user, request.args.get('next')))
        return _renderizar_tela_ou_json(
            'login.html',
            {
                'tela': 'login',
                'autenticado': current_user.is_authenticated,
                'next': url_destino_segura(request.args.get('next'), padrao='/'),
            },
        )

    dados = _ler_dados()
    payload, status = _executar_login(dados)
    if _quer_json():
        return jsonify(payload), status
    if status == 200:
        flash("Login realizado com sucesso.", "success")
        return redirect(payload['redirect_url'])
    flash(payload['erro'], "error")
    proximo = url_destino_segura(dados.get('next') or request.args.get('next'), padrao='/')
    return redirect(url_for('auth.login', next=proximo))


@auth_bp.route('/cadastro', methods=['GET', 'POST'])
def cadastro():
    if request.method == 'GET':
        if current_user.is_authenticated and not _quer_json():
            return redirect(primeira_rota_permitida(current_user))
        return _renderizar_tela_ou_json(
            'cadastro.html',
            {'tela': 'cadastro', 'autenticado': current_user.is_authenticated},
        )

    payload, status = _executar_cadastro(_ler_dados())
    if _quer_json():
        return jsonify(payload), status
    if status == 201:
        flash("Conta criada com sucesso. Bem-vindo ao Fluens!", "success")
        return redirect(payload['redirect_url'])
    flash(payload['erro'], "error")
    return redirect(url_for('auth.cadastro'))


@auth_bp.route('/logout', methods=['POST'])
def logout():
    if current_user.is_authenticated:
        registrar_log_auditoria(acao='logout', categoria='auth', detalhes="Encerrou a sessão.")
    encerrar_sessao_usuario()
    if _quer_json():
        return jsonify({'sucesso': True, 'mensagem': 'Sessão encerrada com sucesso.'}), 200
    flash("Você saiu da sua conta.", "success")
    return redirect(url_for('auth.login'))


@auth_bp.route('/esqueci-senha', methods=['GET', 'POST'])
def esqueci_senha():
    if request.method == 'GET':
        return _renderizar_tela_ou_json('esqueci_senha.html', {'tela': 'esqueci_senha'})

    payload, status = _executar_esqueci_senha(_ler_dados())
    if _quer_json():
        return jsonify(payload), status
    categoria = "success" if status == 200 else "error"
    flash(payload.get('mensagem') or payload.get('erro'), categoria)
    return redirect(url_for('auth.esqueci_senha'))


@auth_bp.route('/redefinir-senha/<token>', methods=['GET', 'POST'])
def redefinir_senha(token):
    if request.method == 'GET':
        try:
            validar_token_redefinicao(token)
        except ErroAutenticacao as exc:
            if _quer_json():
                return jsonify({'valido': False, 'erro': exc.mensagem}), exc.status_code
            flash(exc.mensagem, "error")
            return redirect(url_for('auth.esqueci_senha'))
        resp = current_app.make_response(
            _renderizar_tela_ou_json('redefinir_senha.html', {'tela': 'redefinir_senha', 'valido': True, 'token': token})
        )
        # Evita vazamento do token da URL no cabeçalho Referer ao carregar sub-recursos
        resp.headers['Referrer-Policy'] = 'no-referrer'
        return resp

    payload, status = _executar_redefinicao(token, _ler_dados())
    if _quer_json():
        return jsonify(payload), status
    if status == 200:
        flash(payload['mensagem'], "success")
        return redirect(payload['redirect_url'])
    flash(payload['erro'], "error")
    return redirect(url_for('auth.redefinir_senha', token=token))


@auth_bp.route('/api/auth/csrf', methods=['GET'])
def api_csrf():
    from app.routes import gerar_csrf_token
    return jsonify({'csrf_token': gerar_csrf_token()}), 200


@auth_bp.route('/api/auth/me', methods=['GET'])
def api_me():
    if not current_user.is_authenticated:
        return jsonify({'autenticado': False, 'usuario': None}), 401
    return jsonify({'autenticado': True, 'usuario': current_user.para_dict()}), 200


@auth_bp.route('/api/auth/login', methods=['POST'])
def api_login():
    payload, status = _executar_login(_ler_dados())
    return jsonify(payload), status


@auth_bp.route('/api/auth/cadastro', methods=['POST'])
def api_cadastro():
    payload, status = _executar_cadastro(_ler_dados())
    return jsonify(payload), status


@auth_bp.route('/api/auth/logout', methods=['POST'])
def api_logout():
    if current_user.is_authenticated:
        registrar_log_auditoria(acao='logout', categoria='auth', detalhes="Encerrou a sessão via API.")
    encerrar_sessao_usuario()
    return jsonify({'sucesso': True, 'mensagem': 'Sessão encerrada com sucesso.'}), 200


@auth_bp.route('/api/auth/esqueci-senha', methods=['POST'])
def api_esqueci_senha():
    payload, status = _executar_esqueci_senha(_ler_dados())
    return jsonify(payload), status


@auth_bp.route('/api/auth/redefinir-senha', methods=['POST'])
def api_redefinir_senha():
    dados = _ler_dados()
    payload, status = _executar_redefinicao(str(dados.get('token') or ''), dados)
    return jsonify(payload), status


@auth_bp.route('/api/auth/alterar-senha', methods=['POST'])
@login_required
def api_alterar_senha():
    dados = _ler_dados()
    try:
        usuario = alterar_senha_usuario(
            usuario=current_user._get_current_object(),
            senha_atual=dados.get('senha_atual', ''),
            nova_senha=dados.get('nova_senha', ''),
            confirmar_senha=dados.get('confirmar_senha'),
        )
    except ErroAutenticacao as exc:
        return jsonify({'sucesso': False, 'erro': exc.mensagem}), exc.status_code

    # Atualiza a sessão atual com o novo token_versao enquanto sessões antigas permanecem invalidadas
    from app.routes import gerar_csrf_token
    iniciar_sessao_usuario(usuario, lembrar=False)
    registrar_log_auditoria(
        acao='alterar_senha',
        categoria='auth',
        detalhes="Alterou a própria senha estando autenticado.",
        usuario=usuario,
    )
    return jsonify({
        'sucesso': True,
        'mensagem': 'Senha alterada com sucesso.',
        'csrf_token': gerar_csrf_token(),
    }), 200
