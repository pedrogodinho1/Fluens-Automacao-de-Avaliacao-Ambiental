from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user
from jinja2 import TemplateNotFound
from app.admin_service import (
    CATEGORIAS_LOG,
    ROTULOS_CATEGORIAS_LOG,
    atualizar_permissoes_usuario_admin,
    atualizar_usuario_admin,
    criar_usuario_admin,
    excluir_usuario_admin,
    listar_logs_auditoria,
    listar_usuarios_admin,
    redefinir_senha_usuario_admin,
)
from app.auth_service import ErroAutenticacao, admin_required, iniciar_sessao_usuario
from app.models import CHAVES_PERMISSOES
from app.utils import ler_json_dict


admin_bp = Blueprint('admin', __name__)


def _ler_dados() -> dict:
    if request.is_json:
        return ler_json_dict(request)
    return request.form


def _quer_json() -> bool:
    return request.path.startswith('/api/') or request.is_json or (
        request.accept_mimetypes.best == 'application/json'
    )


def _interpretar_bool(valor) -> bool:
    if isinstance(valor, bool):
        return valor
    return str(valor or '').strip().lower() in ('1', 'true', 'on', 'yes', 'sim')


def _extrair_permissoes(dados) -> dict[str, bool]:
    """Aceita mapa JSON {'excel': true}, lista de chaves ou checkboxes perm_<chave> de formulário HTML."""
    if request.is_json:
        bruto = dados.get('permissoes')
        if isinstance(bruto, dict):
            return {chave: bool(bruto.get(chave, False)) for chave in CHAVES_PERMISSOES}
        if isinstance(bruto, list):
            conjunto = {str(item).strip().lower() for item in bruto}
            return {chave: chave in conjunto for chave in CHAVES_PERMISSOES}
        raise ErroAutenticacao("Informe o mapa ou lista de permissões.", status_code=400)

    lista = request.form.getlist('permissoes')
    if lista:
        conjunto = {str(item).strip().lower() for item in lista}
        return {chave: chave in conjunto for chave in CHAVES_PERMISSOES}
    return {chave: _interpretar_bool(request.form.get(f'perm_{chave}')) for chave in CHAVES_PERMISSOES}


def _renderizar_tela_ou_json(template_nome: str, contexto: dict, status_code: int = 200):
    """Renderiza o template administrativo quando existir ou responde em JSON enquanto for apenas backend."""
    if _quer_json():
        return jsonify(contexto), status_code
    try:
        current_app.jinja_env.get_template(template_nome)
    except TemplateNotFound:
        return jsonify(contexto), status_code
    return render_template(template_nome, **contexto), status_code


def _resposta_acao(sucesso: bool, payload: dict, status_code: int, mensagem: str):
    if _quer_json():
        return jsonify({'sucesso': sucesso, **payload}), status_code
    flash(mensagem, 'success' if sucesso else 'error')
    return redirect(url_for('admin.usuarios'))


@admin_bp.route('/admin/usuarios', methods=['GET'])
@admin_required
def usuarios():
    busca = request.args.get('busca', '')
    papel = request.args.get('papel', '')
    status = request.args.get('status', '')
    ordem = request.args.get('ordem', 'nome_asc')
    dados = listar_usuarios_admin(busca=busca, papel=papel, status=status, ordem=ordem)
    return _renderizar_tela_ou_json(
        'admin_usuarios.html',
        {
            'tela': 'admin_usuarios',
            'filtros': {'busca': busca, 'papel': papel, 'status': status, 'ordem': ordem},
            **dados,
        },
    )


@admin_bp.route('/api/admin/usuarios', methods=['GET'])
@admin_required
def api_listar_usuarios():
    busca = request.args.get('busca', '')
    papel = request.args.get('papel', '')
    status = request.args.get('status', '')
    ordem = request.args.get('ordem', 'nome_asc')
    pagina = request.args.get('pagina')
    por_pagina = request.args.get('por_pagina', 20)
    return jsonify(
        listar_usuarios_admin(
            busca=busca,
            papel=papel,
            status=status,
            ordem=ordem,
            pagina=pagina,
            por_pagina=por_pagina,
        )
    ), 200


@admin_bp.route('/admin/usuarios/criar', methods=['POST'])
@admin_bp.route('/api/admin/usuarios', methods=['POST'])
@admin_required
def criar_usuario():
    dados = _ler_dados()
    permissoes = None
    if request.is_json and 'permissoes' in dados:
        try:
            permissoes = _extrair_permissoes(dados)
        except ErroAutenticacao as exc:
            return _resposta_acao(False, {'erro': exc.mensagem}, exc.status_code, exc.mensagem)
    elif not request.is_json and (request.form.get('definir_permissoes') == '1'):
        permissoes = _extrair_permissoes(dados)

    ativo = True if 'ativo' not in dados else _interpretar_bool(dados.get('ativo'))
    try:
        usuario = criar_usuario_admin(
            admin_ator=current_user,
            nome=dados.get('nome', ''),
            email=dados.get('email', ''),
            senha=dados.get('senha', ''),
            confirmar_senha=dados.get('confirmar_senha'),
            papel=dados.get('papel', 'usuario'),
            ativo=ativo,
            permissoes=permissoes,
        )
    except ErroAutenticacao as exc:
        return _resposta_acao(False, {'erro': exc.mensagem}, exc.status_code, exc.mensagem)

    msg = f"Usuário {usuario.email} criado com sucesso."
    return _resposta_acao(True, {'usuario': usuario.para_dict(), 'mensagem': msg}, 201, msg)


@admin_bp.route('/admin/usuarios/<int:usuario_id>/editar', methods=['POST'])
@admin_bp.route('/api/admin/usuarios/<int:usuario_id>/editar', methods=['POST'])
@admin_required
def editar_usuario(usuario_id: int):
    dados = _ler_dados()
    nome = dados.get('nome') if 'nome' in dados else None
    email = dados.get('email') if 'email' in dados else None
    papel = dados.get('papel') if 'papel' in dados else None
    ativo = _interpretar_bool(dados.get('ativo')) if 'ativo' in dados else None

    try:
        usuario = atualizar_usuario_admin(
            admin_ator=current_user,
            usuario_id=usuario_id,
            nome=nome,
            email=email,
            papel=papel,
            ativo=ativo,
        )
    except ErroAutenticacao as exc:
        return _resposta_acao(False, {'erro': exc.mensagem}, exc.status_code, exc.mensagem)

    msg = f"Dados de {usuario.email} atualizados com sucesso."
    return _resposta_acao(True, {'usuario': usuario.para_dict(), 'mensagem': msg}, 200, msg)


@admin_bp.route('/admin/usuarios/<int:usuario_id>/senha', methods=['POST'])
@admin_bp.route('/api/admin/usuarios/<int:usuario_id>/senha', methods=['POST'])
@admin_required
def redefinir_senha_usuario(usuario_id: int):
    dados = _ler_dados()
    try:
        usuario = redefinir_senha_usuario_admin(
            admin_ator=current_user,
            usuario_id=usuario_id,
            nova_senha=dados.get('nova_senha', ''),
            confirmar_senha=dados.get('confirmar_senha'),
        )
    except ErroAutenticacao as exc:
        return _resposta_acao(False, {'erro': exc.mensagem}, exc.status_code, exc.mensagem)

    # Mantém o próprio admin autenticado caso tenha alterado a própria senha pelo painel
    extra = {}
    if usuario.id == current_user.id:
        from app.routes import gerar_csrf_token
        iniciar_sessao_usuario(usuario, lembrar=False)
        extra['csrf_token'] = gerar_csrf_token()

    msg = f"Senha de {usuario.email} redefinida com sucesso."
    return _resposta_acao(True, {'usuario': usuario.para_dict(), 'mensagem': msg, **extra}, 200, msg)


@admin_bp.route('/admin/usuarios/<int:usuario_id>/permissoes', methods=['POST'])
@admin_bp.route('/api/admin/usuarios/<int:usuario_id>/permissoes', methods=['POST'])
@admin_required
def atualizar_permissoes_usuario(usuario_id: int):
    dados = _ler_dados()
    try:
        permissoes = _extrair_permissoes(dados)
        usuario = atualizar_permissoes_usuario_admin(
            admin_ator=current_user,
            usuario_id=usuario_id,
            permissoes=permissoes,
        )
    except ErroAutenticacao as exc:
        return _resposta_acao(False, {'erro': exc.mensagem}, exc.status_code, exc.mensagem)

    msg = f"Permissões de acesso de {usuario.email} atualizadas."
    return _resposta_acao(True, {'usuario': usuario.para_dict(), 'mensagem': msg}, 200, msg)


@admin_bp.route('/admin/usuarios/<int:usuario_id>/excluir', methods=['POST'])
@admin_bp.route('/api/admin/usuarios/<int:usuario_id>/excluir', methods=['POST'])
@admin_required
def excluir_usuario(usuario_id: int):
    try:
        resumo = excluir_usuario_admin(admin_ator=current_user, usuario_id=usuario_id)
    except ErroAutenticacao as exc:
        return _resposta_acao(False, {'erro': exc.mensagem}, exc.status_code, exc.mensagem)

    msg = f"Conta {resumo['email']} excluída com sucesso."
    return _resposta_acao(True, {'removido': resumo, 'mensagem': msg}, 200, msg)


@admin_bp.route('/admin/logs', methods=['GET'])
@admin_required
def logs():
    busca = request.args.get('busca', '')
    categoria = request.args.get('categoria', '')
    usuario_id = request.args.get('usuario_id') or None
    acao = request.args.get('acao', '')
    pagina = request.args.get('pagina', 1)
    dados = listar_logs_auditoria(
        busca=busca,
        categoria=categoria,
        usuario_id=usuario_id,
        acao=acao,
        pagina=pagina,
        por_pagina=20,
    )
    return _renderizar_tela_ou_json(
        'admin_logs.html',
        {
            'tela': 'admin_logs',
            'categorias': CATEGORIAS_LOG,
            'rotulos_categorias': ROTULOS_CATEGORIAS_LOG,
            'filtros': {
                'busca': busca,
                'categoria': categoria,
                'usuario_id': usuario_id or '',
                'acao': acao,
            },
            **dados,
        },
    )


@admin_bp.route('/api/admin/logs', methods=['GET'])
@admin_required
def api_listar_logs():
    busca = request.args.get('busca', '')
    categoria = request.args.get('categoria', '')
    usuario_id = request.args.get('usuario_id') or None
    acao = request.args.get('acao', '')
    pagina = request.args.get('pagina', 1)
    por_pagina = request.args.get('por_pagina', 20)
    dados = listar_logs_auditoria(
        busca=busca,
        categoria=categoria,
        usuario_id=usuario_id,
        acao=acao,
        pagina=pagina,
        por_pagina=por_pagina,
    )
    return jsonify(dados), 200
