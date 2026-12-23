from datetime import datetime, timedelta, timezone
import logging
import math
import re
import threading
import time
from flask import has_request_context, request
from flask_login import current_user
from sqlalchemy import case, func, or_
from sqlalchemy.exc import IntegrityError
from app import db
from app.auth_service import (
    ErroAutenticacao,
    normalizar_email,
    obter_ip_cliente,
    validar_forca_senha,
    validar_nome_usuario,
)
from app.models import (
    CHAVES_PERMISSOES,
    PAPEIS_USUARIO,
    PERMISSOES_DISPONIVEIS,
    LogAuditoria,
    Usuario,
    normalizar_texto,
)
from app.utils import obter_logger


_LOGGER = logging.getLogger(__name__)
_REGEX_CONTROLE = re.compile(r'[\x00-\x1f\x7f]+')
CATEGORIAS_LOG = ('auth', 'operacao', 'admin', 'seguranca')
RETENCAO_LOGS_DIAS = 7
_INTERVALO_EXPURGO_SEGUNDOS = 600
_EXPURGO_LOCK = threading.Lock()
_ULTIMO_EXPURGO_MONO = 0.0

ROTULOS_CATEGORIAS_LOG = {
    'auth': 'Autenticação',
    'operacao': 'Operação',
    'admin': 'Administração',
    'seguranca': 'Segurança',
}

ROTULOS_ACOES_LOG = {
    'login_sucesso': 'Login realizado',
    'login_falha': 'Falha no login',
    'cadastro': 'Conta cadastrada',
    'logout': 'Sessão encerrada',
    'esqueci_senha': 'Recuperação de senha',
    'redefinir_senha': 'Senha redefinida',
    'alterar_senha': 'Alterou a própria senha',
    'importar_excel': 'Importou planilha Excel',
    'importar_pdf': 'Importou laudo PDF',
    'baixar_pdf': 'Baixou relatório PDF',
    'excluir_laudo': 'Excluiu laudo da sessão',
    'limpar_laudos': 'Limpou laudos da sessão',
    'enviar_alerta_email': 'Enviou alerta por e-mail',
    'ia_pergunta': 'Usou o Assistente IA',
    'ia_diagnostico': 'Gerou diagnóstico com IA',
    'parecer_ia': 'Gerou parecer com IA',
    'admin_criar_usuario': 'Criou conta de usuário',
    'admin_editar_usuario': 'Editou ficha de usuário',
    'admin_redefinir_senha': 'Redefiniu senha de usuário',
    'admin_atualizar_permissoes': 'Atualizou permissões',
    'admin_excluir_usuario': 'Excluiu conta de usuário',
    'acesso_negado': 'Acesso negado',
}


def rotulo_acao_log(acao: str) -> str:
    return ROTULOS_ACOES_LOG.get(acao, acao.replace('_', ' ').capitalize() if acao else 'Evento')


def expurgar_logs_expirados(dias: int = RETENCAO_LOGS_DIAS) -> int:
    """Remove automaticamente registros de auditoria mais antigos que o prazo de retenção (7 dias)."""
    global _ULTIMO_EXPURGO_MONO
    limite = (datetime.now(timezone.utc) - timedelta(days=max(1, int(dias)))).replace(tzinfo=None)
    try:
        removidos = (
            LogAuditoria.query.filter(LogAuditoria.criado_em < limite)
            .delete(synchronize_session=False)
        )
        db.session.commit()
        with _EXPURGO_LOCK:
            _ULTIMO_EXPURGO_MONO = time.monotonic()
        return int(removidos or 0)
    except Exception:
        db.session.rollback()
        obter_logger(_LOGGER).warning("Falha ao expurgar logs de auditoria expirados.")
        return 0


def _expurgar_se_necessario() -> None:
    agora = time.monotonic()
    with _EXPURGO_LOCK:
        if (agora - _ULTIMO_EXPURGO_MONO) < _INTERVALO_EXPURGO_SEGUNDOS:
            return
    expurgar_logs_expirados(RETENCAO_LOGS_DIAS)


def _limpar_texto(valor: str, max_len: int) -> str:
    return _REGEX_CONTROLE.sub(' ', str(valor or '')).strip()[:max_len]


def _escapar_like(termo: str) -> str:
    return termo.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')


def _contar_admins_ativos(excluir_id: int | None = None) -> int:
    consulta = Usuario.query.filter_by(papel='admin', ativo=True)
    if excluir_id is not None:
        consulta = consulta.filter(Usuario.id != excluir_id)
    return consulta.count()


def registrar_log_auditoria(
    acao: str,
    categoria: str = 'operacao',
    detalhes: str = '',
    usuario: Usuario | None = None,
    email_fallback: str = '',
    nome_fallback: str = '',
    rota: str | None = None,
    ip: str | None = None,
) -> None:
    """
    Grava evento de auditoria em auth.db sem propagar exceções para o fluxo principal.
    Nunca registre senhas, tokens ou segredos no campo detalhes.
    """
    cat_valida = categoria if categoria in CATEGORIAS_LOG else 'operacao'

    ator = usuario
    if ator is None and has_request_context() and getattr(current_user, 'is_authenticated', False):
        ator = current_user

    uid = getattr(ator, 'id', None) if ator is not None else None
    email = getattr(ator, 'email', None) or email_fallback or 'anonimo'
    nome = getattr(ator, 'nome', None) or nome_fallback or ('Anônimo' if email == 'anonimo' else email)

    ip_final = ip if ip is not None else (obter_ip_cliente() if has_request_context() else '')
    rota_final = rota if rota is not None else (request.path if has_request_context() else '')

    registro = LogAuditoria(
        usuario_id=uid,
        usuario_email=_limpar_texto(email, 254),
        usuario_nome=_limpar_texto(nome, 120),
        categoria=cat_valida,
        acao=_limpar_texto(acao, 60),
        detalhes=_limpar_texto(detalhes, 400),
        ip=_limpar_texto(ip_final, 64),
        rota=_limpar_texto(rota_final, 160),
    )
    try:
        db.session.add(registro)
        db.session.commit()
    except Exception:
        db.session.rollback()
        obter_logger(_LOGGER).warning("Falha ao gravar log de auditoria (%s).", acao)
        return
    _expurgar_se_necessario()


def listar_usuarios_admin(
    busca: str = '',
    papel: str = '',
    status: str = '',
    ordem: str = 'nome_asc',
    pagina: int | None = None,
    por_pagina: int = 20,
) -> dict:
    """Lista usuários cadastrados em auth.db com filtros, ordenação alfabética, KPIs e paginação opcional."""
    resumo = db.session.query(
        func.count(Usuario.id),
        func.coalesce(func.sum(case((Usuario.ativo.is_(True), 1), else_=0)), 0),
        func.coalesce(func.sum(case((Usuario.ativo.is_(False), 1), else_=0)), 0),
        func.coalesce(func.sum(case((Usuario.papel == 'admin', 1), else_=0)), 0),
    ).one()

    consulta = Usuario.query
    termo = _limpar_texto(busca, 120).lower()
    if termo:
        padrao = f"%{_escapar_like(termo)}%"
        consulta = consulta.filter(
            or_(
                func.lower(Usuario.nome).like(padrao, escape='\\'),
                func.lower(Usuario.email).like(padrao, escape='\\'),
            )
        )

    if papel in PAPEIS_USUARIO:
        consulta = consulta.filter(Usuario.papel == papel)
    if status == 'ativo':
        consulta = consulta.filter(Usuario.ativo.is_(True))
    elif status == 'inativo':
        consulta = consulta.filter(Usuario.ativo.is_(False))

    mapa_ordem = {
        'nome_asc': (func.lower(Usuario.nome).asc(), Usuario.id.asc()),
        'nome_desc': (func.lower(Usuario.nome).desc(), Usuario.id.asc()),
        'email_asc': (func.lower(Usuario.email).asc(), Usuario.id.asc()),
        'email_desc': (func.lower(Usuario.email).desc(), Usuario.id.asc()),
    }
    criterios_ordem = mapa_ordem.get(str(ordem or '').strip().lower(), mapa_ordem['nome_asc'])

    try:
        por_pagina_limpo = max(1, min(100, int(por_pagina)))
    except (TypeError, ValueError):
        por_pagina_limpo = 20

    total_filtrado = consulta.count()
    total_paginas = max(1, math.ceil(total_filtrado / por_pagina_limpo))

    if pagina is not None:
        try:
            pagina_limpa = max(1, int(pagina))
        except (TypeError, ValueError):
            pagina_limpa = 1
        pagina_efetiva = min(pagina_limpa, total_paginas)
        usuarios = (
            consulta.order_by(*criterios_ordem)
            .offset((pagina_efetiva - 1) * por_pagina_limpo)
            .limit(por_pagina_limpo)
            .all()
        )
    else:
        pagina_efetiva = 1
        usuarios = consulta.order_by(*criterios_ordem).all()

    return {
        'usuarios': [u.para_dict() for u in usuarios],
        'paginacao': {
            'pagina': pagina_efetiva,
            'por_pagina': por_pagina_limpo,
            'total': total_filtrado,
            'total_paginas': total_paginas,
        },
        'kpis': {
            'total': int(resumo[0] or 0),
            'ativos': int(resumo[1] or 0),
            'inativos': int(resumo[2] or 0),
            'admins': int(resumo[3] or 0),
        },
        'permissoes_disponiveis': [
            {'chave': chave, 'rotulo': rotulo, 'descricao': desc}
            for chave, rotulo, desc in PERMISSOES_DISPONIVEIS
        ],
    }


def _normalizar_permissoes_entrada(permissoes) -> dict[str, bool]:
    if not isinstance(permissoes, dict):
        raise ErroAutenticacao("Formato de permissões inválido.", status_code=400)
    return {chave: bool(permissoes.get(chave, False)) for chave in CHAVES_PERMISSOES}


def criar_usuario_admin(
    admin_ator: Usuario,
    nome: str,
    email: str,
    senha: str,
    confirmar_senha: str | None = None,
    papel: str = 'usuario',
    ativo: bool = True,
    permissoes: dict[str, bool] | None = None,
) -> Usuario:
    """Cria uma conta pelo painel administrativo com papel e permissões iniciais configuráveis."""
    nome_limpo = validar_nome_usuario(nome)
    email_limpo = normalizar_email(email)
    senha_valida = validar_forca_senha(senha, confirmar_senha=confirmar_senha)

    papel_limpo = str(papel or 'usuario').strip().lower()
    if papel_limpo not in PAPEIS_USUARIO:
        raise ErroAutenticacao("Perfil de usuário inválido. Use 'usuario' ou 'admin'.", status_code=400)

    if Usuario.query.filter_by(email=email_limpo).first() is not None:
        raise ErroAutenticacao("Já existe uma conta cadastrada com este e-mail.", status_code=409)

    usuario = Usuario(
        nome=nome_limpo,
        email=email_limpo,
        papel=papel_limpo,
        ativo=bool(ativo),
        token_versao=1,
    )
    usuario.definir_senha(senha_valida, invalidar_sessoes=False)
    if papel_limpo == 'usuario' and permissoes is not None:
        usuario.definir_permissoes(_normalizar_permissoes_entrada(permissoes))

    try:
        db.session.add(usuario)
        db.session.commit()
    except IntegrityError as exc:
        db.session.rollback()
        raise ErroAutenticacao("Já existe uma conta cadastrada com este e-mail.", status_code=409) from exc
    except Exception:
        db.session.rollback()
        raise

    registrar_log_auditoria(
        acao='admin_criar_usuario',
        categoria='admin',
        detalhes=f"Criou conta {usuario.email} (perfil={usuario.papel}, ativo={usuario.ativo}).",
        usuario=admin_ator,
    )
    return usuario


def atualizar_usuario_admin(
    admin_ator: Usuario,
    usuario_id: int,
    nome: str | None = None,
    email: str | None = None,
    papel: str | None = None,
    ativo: bool | None = None,
) -> Usuario:
    """
    Atualiza nome, e-mail, perfil ou status de uma conta.
    Impede auto-rebaixamento, auto-desativação e remoção do último administrador ativo.
    """
    usuario = db.session.get(Usuario, usuario_id)
    if usuario is None:
        raise ErroAutenticacao("Usuário não encontrado.", status_code=404)

    alteracoes = []
    invalidar_sessoes = False

    if nome is not None:
        novo_nome = validar_nome_usuario(nome)
        if novo_nome != usuario.nome:
            usuario.nome = novo_nome
            alteracoes.append('nome')

    if email is not None:
        novo_email = normalizar_email(email)
        if novo_email != usuario.email:
            duplicado = Usuario.query.filter(Usuario.email == novo_email, Usuario.id != usuario.id).first()
            if duplicado is not None:
                raise ErroAutenticacao("Já existe outra conta usando este e-mail.", status_code=409)
            usuario.email = novo_email
            alteracoes.append(f'email->{novo_email}')
            invalidar_sessoes = True

    if papel is not None:
        novo_papel = str(papel).strip().lower()
        if novo_papel not in PAPEIS_USUARIO:
            raise ErroAutenticacao("Perfil inválido. Use 'usuario' ou 'admin'.", status_code=400)
        if novo_papel != usuario.papel:
            if usuario.id == admin_ator.id and novo_papel != 'admin':
                raise ErroAutenticacao("Você não pode remover o próprio perfil de administrador.", status_code=400)
            if usuario.papel == 'admin' and usuario.ativo and novo_papel != 'admin':
                if _contar_admins_ativos(excluir_id=usuario.id) == 0:
                    raise ErroAutenticacao("Não é possível rebaixar o último administrador ativo.", status_code=400)
            usuario.papel = novo_papel
            alteracoes.append(f'papel->{novo_papel}')
            if novo_papel != 'admin':
                invalidar_sessoes = True

    if ativo is not None:
        novo_ativo = bool(ativo)
        if novo_ativo != bool(usuario.ativo):
            if usuario.id == admin_ator.id and not novo_ativo:
                raise ErroAutenticacao("Você não pode desativar a própria conta.", status_code=400)
            if usuario.papel == 'admin' and not novo_ativo:
                if _contar_admins_ativos(excluir_id=usuario.id) == 0:
                    raise ErroAutenticacao("Não é possível desativar o último administrador ativo.", status_code=400)
            usuario.ativo = novo_ativo
            alteracoes.append('ativo' if novo_ativo else 'inativo')
            if not novo_ativo:
                invalidar_sessoes = True

    if invalidar_sessoes and usuario.id != admin_ator.id:
        usuario.token_versao = (usuario.token_versao or 1) + 1

    try:
        db.session.commit()
    except IntegrityError as exc:
        db.session.rollback()
        raise ErroAutenticacao("Já existe outra conta usando este e-mail.", status_code=409) from exc
    except Exception:
        db.session.rollback()
        raise

    if alteracoes:
        registrar_log_auditoria(
            acao='admin_editar_usuario',
            categoria='admin',
            detalhes=f"Editou {usuario.email}: {', '.join(alteracoes)}.",
            usuario=admin_ator,
        )
    return usuario


def redefinir_senha_usuario_admin(
    admin_ator: Usuario,
    usuario_id: int,
    nova_senha: str,
    confirmar_senha: str | None = None,
) -> Usuario:
    """Define uma nova senha para o usuário alvo e incrementa token_versao para encerrar sessões antigas."""
    usuario = db.session.get(Usuario, usuario_id)
    if usuario is None:
        raise ErroAutenticacao("Usuário não encontrado.", status_code=404)

    senha_valida = validar_forca_senha(nova_senha, confirmar_senha=confirmar_senha)
    usuario.definir_senha(senha_valida, invalidar_sessoes=True)

    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    registrar_log_auditoria(
        acao='admin_redefinir_senha',
        categoria='admin',
        detalhes=f"Redefiniu a senha da conta {usuario.email}.",
        usuario=admin_ator,
    )
    return usuario


def atualizar_permissoes_usuario_admin(
    admin_ator: Usuario,
    usuario_id: int,
    permissoes: dict[str, bool],
) -> Usuario:
    """Atualiza as permissões de acesso por página de um usuário comum."""
    usuario = db.session.get(Usuario, usuario_id)
    if usuario is None:
        raise ErroAutenticacao("Usuário não encontrado.", status_code=404)
    if usuario.eh_admin:
        raise ErroAutenticacao("Contas administradoras possuem acesso integral a todas as páginas.", status_code=400)

    normalizado = _normalizar_permissoes_entrada(permissoes)
    usuario.definir_permissoes(normalizado)

    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    ativas = [chave for chave in CHAVES_PERMISSOES if normalizado.get(chave)]
    resumo_ativas = ', '.join(ativas) if ativas else 'nenhuma'
    registrar_log_auditoria(
        acao='admin_atualizar_permissoes',
        categoria='admin',
        detalhes=f"Atualizou permissões de {usuario.email}: [{resumo_ativas}].",
        usuario=admin_ator,
    )
    return usuario


def excluir_usuario_admin(admin_ator: Usuario, usuario_id: int) -> dict:
    """Exclui uma conta preservando o histórico de auditoria (usuario_id passa para NULL)."""
    usuario = db.session.get(Usuario, usuario_id)
    if usuario is None:
        raise ErroAutenticacao("Usuário não encontrado.", status_code=404)
    if usuario.id == admin_ator.id:
        raise ErroAutenticacao("Você não pode excluir a própria conta.", status_code=400)
    if usuario.papel == 'admin' and usuario.ativo and _contar_admins_ativos(excluir_id=usuario.id) == 0:
        raise ErroAutenticacao("Não é possível excluir o último administrador ativo.", status_code=400)

    resumo = {'id': usuario.id, 'nome': usuario.nome, 'email': usuario.email, 'papel': usuario.papel}
    try:
        db.session.delete(usuario)
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    registrar_log_auditoria(
        acao='admin_excluir_usuario',
        categoria='admin',
        detalhes=f"Excluiu a conta {resumo['email']} (perfil={resumo['papel']}).",
        usuario=admin_ator,
    )
    return resumo


def listar_logs_auditoria(
    busca: str = '',
    categoria: str = '',
    usuario_id: int | None = None,
    acao: str = '',
    pagina: int = 1,
    por_pagina: int = 20,
) -> dict:
    """Consulta paginada dos logs de auditoria em auth.db com retenção de 7 dias, KPIs e filtros."""
    expurgar_logs_expirados(RETENCAO_LOGS_DIAS)

    try:
        pagina_limpa = max(1, int(pagina))
    except (TypeError, ValueError):
        pagina_limpa = 1
    try:
        por_pagina_limpo = max(1, min(100, int(por_pagina)))
    except (TypeError, ValueError):
        por_pagina_limpo = 20

    kpis_row = db.session.query(
        func.count(LogAuditoria.id),
        func.coalesce(func.sum(case((LogAuditoria.categoria == 'auth', 1), else_=0)), 0),
        func.coalesce(func.sum(case((LogAuditoria.categoria == 'operacao', 1), else_=0)), 0),
        func.coalesce(func.sum(case((LogAuditoria.categoria == 'admin', 1), else_=0)), 0),
        func.coalesce(func.sum(case((LogAuditoria.categoria == 'seguranca', 1), else_=0)), 0),
    ).one()

    consulta = LogAuditoria.query
    termo = _limpar_texto(busca, 120).lower()
    if termo:
        padrao = f"%{_escapar_like(termo)}%"
        termo_norm = normalizar_texto(termo)
        acoes_casadas = [
            cod for cod, rotulo in ROTULOS_ACOES_LOG.items()
            if termo_norm and termo_norm in normalizar_texto(rotulo)
        ]
        condicoes_busca = [
            func.lower(LogAuditoria.usuario_email).like(padrao, escape='\\'),
            func.lower(LogAuditoria.usuario_nome).like(padrao, escape='\\'),
            func.lower(LogAuditoria.acao).like(padrao, escape='\\'),
            func.lower(LogAuditoria.detalhes).like(padrao, escape='\\'),
            func.lower(LogAuditoria.rota).like(padrao, escape='\\'),
        ]
        if acoes_casadas:
            condicoes_busca.append(LogAuditoria.acao.in_(acoes_casadas))
        consulta = consulta.filter(or_(*condicoes_busca))

    if categoria in CATEGORIAS_LOG:
        consulta = consulta.filter(LogAuditoria.categoria == categoria)

    if usuario_id is not None:
        try:
            uid_int = int(usuario_id)
            consulta = consulta.filter(LogAuditoria.usuario_id == uid_int)
        except (TypeError, ValueError):
            pass

    acao_limpa = _limpar_texto(acao, 60)
    if acao_limpa:
        consulta = consulta.filter(LogAuditoria.acao == acao_limpa)

    total_filtrado = consulta.count()
    total_paginas = max(1, math.ceil(total_filtrado / por_pagina_limpo))
    pagina_efetiva = min(pagina_limpa, total_paginas)

    itens = (
        consulta.order_by(LogAuditoria.id.desc())
        .offset((pagina_efetiva - 1) * por_pagina_limpo)
        .limit(por_pagina_limpo)
        .all()
    )

    logs_formatados = []
    for item in itens:
        dados_item = item.para_dict()
        dados_item['acao_rotulo'] = rotulo_acao_log(item.acao)
        dados_item['categoria_rotulo'] = ROTULOS_CATEGORIAS_LOG.get(item.categoria, item.categoria)
        logs_formatados.append(dados_item)

    usuarios_filtro = [
        {'id': u.id, 'nome': u.nome, 'email': u.email}
        for u in Usuario.query.order_by(func.lower(Usuario.nome)).all()
    ]

    return {
        'logs': logs_formatados,
        'retencao_dias': RETENCAO_LOGS_DIAS,
        'paginacao': {
            'pagina': pagina_efetiva,
            'por_pagina': por_pagina_limpo,
            'total': total_filtrado,
            'total_paginas': total_paginas,
        },
        'kpis': {
            'total': int(kpis_row[0] or 0),
            'auth': int(kpis_row[1] or 0),
            'operacao': int(kpis_row[2] or 0),
            'admin': int(kpis_row[3] or 0),
            'seguranca': int(kpis_row[4] or 0),
        },
        'usuarios_filtro': usuarios_filtro,
    }
