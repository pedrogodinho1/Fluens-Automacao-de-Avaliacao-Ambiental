import gzip
import hmac
import os
import re
import secrets
import zipfile
from flask import abort, render_template, request, redirect, url_for, flash, send_file, jsonify, session, make_response
from flask_login import current_user
from werkzeug.exceptions import HTTPException
from app import app
from app.admin_service import registrar_log_auditoria
from app.auth_service import primeira_rota_permitida, url_destino_segura
from app.services import (
    listar_laudos_sessao,
    importar_relatorio_excel,
    importar_relatorio_pdf,
    obter_contexto_relatorio,
    gerar_pdf_relatorio,
    obter_dados_dashboard,
    excluir_laudo,
    limpar_todos_laudos,
)
from app.email_alerts import disparar_alertas_automaticos_importacao
from app.utils import formatar_variacao_numerica, sanitizar_slug_arquivo


def gerar_csrf_token() -> str:
    token = session.get('csrf_token')
    if not token:
        token = secrets.token_hex(32)
        session['csrf_token'] = token
    return token


_MAX_XLSX_DESCOMPRIMIDO_BYTES = 50 * 1024 * 1024
_MAX_XLSX_ENTRADAS_ZIP = 500
_REGEX_XML_INSEGURO = re.compile(rb'<!(?:DOCTYPE|ENTITY)\b', re.IGNORECASE)
_REGEX_NOME_ARQUIVO_CTRL = re.compile(r'[\x00-\x1f\x7f]+')
_GZIP_TAMANHO_MINIMO = 1024
_TIPOS_COMPRIMIVEIS = (
    'text/html',
    'application/json',
    'text/css',
    'text/javascript',
    'application/javascript',
    'text/plain',
    'image/svg+xml',
)


def _sanitizar_nome_arquivo(nome: str, fallback: str = 'arquivo') -> str:
    bruto = str(nome or '').replace('\\', '/')
    base = os.path.basename(bruto)
    limpo = _REGEX_NOME_ARQUIVO_CTRL.sub('', base).strip()
    return (limpo or fallback)[:255]


def validar_assinatura_arquivo(arquivo, tipo: str) -> bool:
    """Confere magic bytes e estrutura interna (.xlsx protegido contra ZIP falso, zip-bomb e XXE)."""
    cabecalho = arquivo.stream.read(8)
    arquivo.stream.seek(0)
    if tipo == 'pdf':
        return cabecalho.startswith(b'%PDF-')
    if tipo == 'excel':
        if not cabecalho.startswith(b'PK\x03\x04'):
            return False
        try:
            with zipfile.ZipFile(arquivo.stream, 'r') as zf:
                infos = zf.infolist()
                if not infos or len(infos) > _MAX_XLSX_ENTRADAS_ZIP:
                    return False

                nomes_lower = set()
                tamanho_declarado = 0
                for info in infos:
                    # Rejeita entradas criptografadas ou com path traversal
                    if info.flag_bits & 0x1:
                        return False
                    nome = info.filename
                    if nome.startswith(('/', '\\')) or '..' in nome.replace('\\', '/').split('/'):
                        return False
                    nomes_lower.add(nome.lower())
                    tamanho_declarado += info.file_size
                    if tamanho_declarado > _MAX_XLSX_DESCOMPRIMIDO_BYTES:
                        return False

                if '[content_types].xml' not in nomes_lower or 'xl/workbook.xml' not in nomes_lower:
                    return False

                # Valida tamanho real descomprimido (evita zip-bomb com header forjado) e bloqueia XXE/Billion Laughs
                tamanho_real = 0
                for info in infos:
                    eh_xml = info.filename.lower().endswith(('.xml', '.rels'))
                    cauda = b''
                    with zf.open(info, 'r') as entrada:
                        while True:
                            bloco = entrada.read(65536)
                            if not bloco:
                                break
                            tamanho_real += len(bloco)
                            if tamanho_real > _MAX_XLSX_DESCOMPRIMIDO_BYTES:
                                return False
                            if eh_xml:
                                janela = cauda + bloco
                                if _REGEX_XML_INSEGURO.search(janela):
                                    return False
                                cauda = bloco[-32:]
                return True
        except (zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError, OSError, ValueError):
            return False
        finally:
            arquivo.stream.seek(0)
    return False


@app.template_filter('formatar_delta')
def formatar_delta_filtro(valor) -> str:
    return formatar_variacao_numerica(valor)


@app.context_processor
def injetar_csrf_token():
    return {'csrf_token': gerar_csrf_token}


def _redirecionar_origem(origem: str):
    if origem == 'dashboard':
        return redirect(url_for('dashboard'))
    if origem == 'importar_pdf':
        return redirect(url_for('importar_pdf'))
    if origem == 'login':
        return redirect(url_for('auth.login'))
    if origem == 'cadastro':
        return redirect(url_for('auth.cadastro'))
    if origem == 'esqueci_senha':
        return redirect(url_for('auth.esqueci_senha'))
    if origem == 'admin_usuarios':
        return redirect(url_for('admin.usuarios'))
    return redirect(url_for('index'))


# Lista explícita de endpoints liberados sem login (deny-by-default para novas rotas)
_ENDPOINTS_PUBLICOS = frozenset({
    'static',
    'auth.login',
    'auth.cadastro',
    'auth.logout',
    'auth.esqueci_senha',
    'auth.redefinir_senha',
    'auth.api_csrf',
    'auth.api_me',
    'auth.api_login',
    'auth.api_cadastro',
    'auth.api_logout',
    'auth.api_esqueci_senha',
    'auth.api_redefinir_senha',
})


# Mapa de permissões por endpoint interno: qualquer permissão da tupla libera o acesso
_PERMISSOES_POR_ENDPOINT = {
    'index': ('excel',),
    'importar': ('excel',),
    'importar_pdf': ('pdf',),
    'dashboard': ('dashboard',),
    'api_dashboard': ('dashboard',),
    'ver_relatorio': ('excel', 'pdf', 'dashboard'),
    'baixar_relatorio_pdf': ('excel', 'pdf', 'dashboard'),
    'excluir_laudo_rota': ('excel', 'pdf', 'dashboard'),
    'limpar_laudos_rota': ('excel', 'pdf', 'dashboard'),
    'parecer.baixar_parecer_txt': ('excel', 'pdf', 'dashboard'),
    'parecer.api_obter_parecer': ('excel', 'pdf', 'dashboard'),
    'parecer.gerar_parecer_ia_rota': ('ia',),
    'tendencias.tendencias': ('tendencias',),
    'tendencias.api_tendencias': ('tendencias',),
    'ia.assistente_ia': ('ia',),
    'ia.api_ia_status': ('ia',),
    'ia.api_ia_perguntar': ('ia',),
    'ia.api_ia_diagnostico': ('ia',),
    'ia.api_ia_limpar': ('ia',),
    'alertas.enviar_alerta_form': ('alertas',),
    'alertas.enviar_alerta_laudo_rota': ('alertas',),
    'alertas.previsualizar_alerta_email': ('alertas',),
    'alertas.api_enviar_alerta': ('alertas',),
}


@app.before_request
def exigir_autenticacao_global():
    """
    Bloqueia acesso anônimo às rotas internas usando allowlist explícita de endpoints públicos
    e aplica o controle de permissões por página para usuários comuns.
    """
    endpoint = request.endpoint
    if endpoint is None or endpoint in _ENDPOINTS_PUBLICOS:
        return None
    if not current_user.is_authenticated:
        if request.path.startswith('/api/') or request.is_json:
            return jsonify({'erro': 'Autenticação necessária para acessar este recurso.'}), 401
        proximo = url_destino_segura(request.full_path.rstrip('?'), padrao='/')
        return redirect(url_for('auth.login', next=proximo))

    if endpoint.startswith('admin.'):
        if not getattr(current_user, 'eh_admin', False):
            registrar_log_auditoria(
                acao='acesso_negado',
                categoria='seguranca',
                detalhes=f"Tentou acessar rota administrativa ({endpoint}) sem permissão.",
            )
            abort(403)
        return None

    permissoes_aceitas = _PERMISSOES_POR_ENDPOINT.get(endpoint)
    if permissoes_aceitas and not any(current_user.tem_permissao(p) for p in permissoes_aceitas):
        registrar_log_auditoria(
            acao='acesso_negado',
            categoria='seguranca',
            detalhes=f"Acesso bloqueado ao módulo '{'/'.join(permissoes_aceitas)}' ({endpoint}).",
        )
        abort(403)
    return None


@app.before_request
def validar_csrf():
    """Valida o token CSRF em requisições que alteram estado (POST/PUT/DELETE/PATCH)."""
    if request.method not in ('POST', 'PUT', 'DELETE', 'PATCH'):
        return None
    token_sessao = session.get('csrf_token', '')
    token_enviado = request.form.get('csrf_token') or request.headers.get('X-CSRF-Token', '')
    if not token_sessao or not token_enviado or not hmac.compare_digest(token_sessao, token_enviado):
        mensagem = "Sessão expirada ou requisição inválida. Recarregue a página e tente novamente."
        if request.path.startswith('/api/') or request.is_json:
            return jsonify({'erro': mensagem}), 403
        flash(mensagem, "error")
        mapa_rotas = {
            '/importar-pdf': 'importar_pdf',
            '/login': 'login',
            '/cadastro': 'cadastro',
            '/esqueci-senha': 'esqueci_senha',
        }
        if request.path.startswith('/redefinir-senha/'):
            origem = 'esqueci_senha'
        elif request.path.startswith('/admin/'):
            origem = 'admin_usuarios'
        else:
            origem = mapa_rotas.get(request.path) or request.form.get('origem', 'index')
        return _redirecionar_origem(origem)
    return None


@app.after_request
def aplicar_cabecalhos_seguranca(response):
    """Adiciona cabeçalhos HTTP de segurança (CSP, clickjacking, MIME sniffing e controle de cache)."""
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'DENY')
    response.headers.setdefault('Referrer-Policy', 'same-origin')
    response.headers.setdefault('Permissions-Policy', 'geolocation=(), microphone=(), camera=()')
    response.headers.setdefault(
        'Content-Security-Policy',
        "default-src 'self'; "
        "script-src 'self' https://cdn.jsdelivr.net; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com data:; "
        "img-src 'self' data: blob:; "
        "connect-src 'self'; "
        "object-src 'none'; "
        "base-uri 'self'; "
        "frame-ancestors 'none'; "
        "form-action 'self'"
    )
    if app.config.get('SESSION_COOKIE_SECURE'):
        response.headers.setdefault('Strict-Transport-Security', 'max-age=31536000; includeSubDomains')
    if not request.path.startswith('/static/'):
        response.headers.setdefault('Cache-Control', 'no-store')

    # Comprime respostas textuais/JSON relevantes via gzip quando o cliente suportar
    if (
        not response.direct_passthrough
        and 'Content-Encoding' not in response.headers
        and 200 <= response.status_code < 300
        and 'gzip' in request.headers.get('Accept-Encoding', '').lower()
        and (response.mimetype or '') in _TIPOS_COMPRIMIVEIS
    ):
        dados_resp = response.get_data()
        if len(dados_resp) >= _GZIP_TAMANHO_MINIMO:
            comprimido = gzip.compress(dados_resp, compresslevel=6)
            if len(comprimido) < len(dados_resp):
                response.set_data(comprimido)
                response.headers['Content-Encoding'] = 'gzip'
                response.headers['Content-Length'] = str(len(comprimido))
                response.vary.add('Accept-Encoding')

    return response


@app.route('/')
def index():
    campanhas = listar_laudos_sessao(ordem_desc=True)
    return render_template('index.html', campanhas=campanhas)


@app.route('/importar', methods=['POST'])
def importar():
    """Valida a planilha Excel enviada, executa a análise ambiental e renderiza o parecer."""
    if 'arquivo' not in request.files:
        flash("Nenhum arquivo enviado. Selecione uma planilha Excel (.xlsx).", "error")
        return redirect(url_for('index'))

    arquivo = request.files['arquivo']
    if not arquivo.filename:
        flash("Nenhum arquivo selecionado.", "error")
        return redirect(url_for('index'))

    nome_lower = arquivo.filename.lower()
    if nome_lower.endswith('.xls'):
        flash("Formato legado .xls não é suportado. Salve a planilha como .xlsx e tente novamente.", "error")
        return redirect(url_for('index'))

    if not nome_lower.endswith('.xlsx'):
        flash("Formato inválido. Envie uma planilha Excel no formato .xlsx.", "error")
        return redirect(url_for('index'))

    if not validar_assinatura_arquivo(arquivo, 'excel'):
        flash("O conteúdo do arquivo não corresponde a uma planilha Excel válida (.xlsx).", "error")
        return redirect(url_for('index'))

    nome_seguro = _sanitizar_nome_arquivo(arquivo.filename, fallback='planilha.xlsx')
    try:
        resultado = importar_relatorio_excel(arquivo, nome_arquivo=nome_seguro)
        registrar_log_auditoria(
            acao='importar_excel',
            categoria='operacao',
            detalhes=f"Importou planilha '{nome_seguro}' ({len(resultado.get('campanhas_processadas', []))} campanha(s)).",
        )
        disparar_alertas_automaticos_importacao(resultado)
        return render_template('relatorio.html', resultado=resultado)
    except ValueError as e:
        flash(f"Não foi possível processar a planilha: {e}", "error")
        return redirect(url_for('index'))
    except Exception:
        app.logger.exception("Erro inesperado ao processar planilha Excel.")
        flash("Não foi possível processar a planilha enviada. Verifique se o arquivo está íntegro e no padrão esperado.", "error")
        return redirect(url_for('index'))


@app.route('/importar-pdf', methods=['GET', 'POST'])
def importar_pdf():
    """Exibe a tela de leitura de PDF (GET) ou extrai e analisa o laudo enviado (POST)."""
    if request.method == 'GET':
        campanhas = listar_laudos_sessao(ordem_desc=True)
        return render_template('importar_pdf.html', campanhas=campanhas)

    if 'arquivo_pdf' not in request.files:
        flash("Nenhum arquivo enviado. Selecione um laudo laboratorial em formato PDF.", "error")
        return redirect(url_for('importar_pdf'))

    arquivo = request.files['arquivo_pdf']
    if not arquivo.filename:
        flash("Nenhum arquivo selecionado.", "error")
        return redirect(url_for('importar_pdf'))

    if not arquivo.filename.lower().endswith('.pdf'):
        flash("Formato inválido. Por favor, selecione um arquivo PDF (.pdf).", "error")
        return redirect(url_for('importar_pdf'))

    if not validar_assinatura_arquivo(arquivo, 'pdf'):
        flash("O conteúdo do arquivo não corresponde a um documento PDF válido.", "error")
        return redirect(url_for('importar_pdf'))

    nome_seguro = _sanitizar_nome_arquivo(arquivo.filename, fallback='laudo.pdf')
    try:
        resultado = importar_relatorio_pdf(arquivo, nome_arquivo=nome_seguro)
        registrar_log_auditoria(
            acao='importar_pdf',
            categoria='operacao',
            detalhes=f"Importou laudo PDF '{nome_seguro}'.",
        )
        disparar_alertas_automaticos_importacao(resultado)
        return render_template('relatorio.html', resultado=resultado)
    except ValueError as e:
        flash(f"Não foi possível processar o laudo em PDF: {e}", "error")
        return redirect(url_for('importar_pdf'))
    except Exception:
        app.logger.exception("Erro inesperado ao processar laudo PDF.")
        flash("Não foi possível processar o laudo em PDF. Verifique se o arquivo está íntegro.", "error")
        return redirect(url_for('importar_pdf'))


@app.route('/dashboard')
def dashboard():
    campanha = request.args.get('campanha', 'todas')
    parametro = request.args.get('parametro', '')
    dados = obter_dados_dashboard(campanha_filtro=campanha, parametro_filtro=parametro)
    return render_template('dashboard.html', dados=dados)


@app.route('/api/dashboard')
def api_dashboard():
    campanha = request.args.get('campanha', 'todas')
    parametro = request.args.get('parametro', '')
    dados = obter_dados_dashboard(campanha_filtro=campanha, parametro_filtro=parametro)
    return jsonify(dados)


@app.route('/relatorio/<path:codigo_laudo>/pdf')
def baixar_relatorio_pdf(codigo_laudo):
    """Gera o relatório técnico em PDF na memória via xhtml2pdf e entrega para download."""
    try:
        contexto = obter_contexto_relatorio(codigo_laudo)
        pdf_buffer = gerar_pdf_relatorio(contexto)

        data_str = contexto['laudo'].data_coleta.strftime('%Y%m%d')
        codigo_seguro = sanitizar_slug_arquivo(codigo_laudo, fallback='laudo')
        nome_arquivo = f"relatorio_efluentes_{codigo_seguro}_{data_str}.pdf"
        registrar_log_auditoria(
            acao='baixar_pdf',
            categoria='operacao',
            detalhes=f"Baixou PDF do laudo '{codigo_laudo}'.",
        )

        return send_file(
            pdf_buffer,
            mimetype="application/pdf",
            as_attachment=True,
            download_name=nome_arquivo
        )
    except HTTPException:
        raise
    except Exception:
        app.logger.exception("Erro ao gerar PDF do laudo %r.", codigo_laudo)
        flash("Não foi possível gerar o arquivo PDF no momento.", "error")
        return redirect(url_for('ver_relatorio', codigo_laudo=codigo_laudo))


@app.route('/relatorio/<path:codigo_laudo>')
def ver_relatorio(codigo_laudo):
    contexto = obter_contexto_relatorio(codigo_laudo)
    return render_template('relatorio.html', **contexto)


@app.route('/laudo/<path:codigo_laudo>/excluir', methods=['POST'])
def excluir_laudo_rota(codigo_laudo):
    origem = request.form.get('origem', 'index')
    try:
        removido = excluir_laudo(codigo_laudo)
        if removido:
            registrar_log_auditoria(
                acao='excluir_laudo',
                categoria='operacao',
                detalhes=f"Excluiu o laudo '{codigo_laudo}' da sessão.",
            )
            flash(f"Laudo '{codigo_laudo}' excluído com sucesso.", "success")
        else:
            flash(f"Laudo '{codigo_laudo}' não encontrado.", "error")
    except Exception:
        app.logger.exception("Erro ao excluir laudo %r.", codigo_laudo)
        flash("Não foi possível excluir o laudo.", "error")

    return _redirecionar_origem(origem)


@app.route('/laudos/limpar', methods=['POST'])
def limpar_laudos_rota():
    origem = request.form.get('origem', 'index')
    try:
        total = limpar_todos_laudos()
        if total > 0:
            registrar_log_auditoria(
                acao='limpar_laudos',
                categoria='operacao',
                detalhes=f"Limpou {total} campanha(s) da sessão.",
            )
            flash(f"Histórico limpo: {total} campanha(s) removida(s). Pronto para novas importações.", "success")
        else:
            flash("Não há campanhas carregadas na sessão para remover.", "success")
    except Exception:
        app.logger.exception("Erro ao limpar historico de laudos.")
        flash("Não foi possível limpar o histórico.", "error")

    return _redirecionar_origem(origem)


@app.errorhandler(413)
def arquivo_muito_grande(_error):
    mensagem = "O arquivo enviado excede o limite máximo permitido de 16 MB."
    if request.path.startswith('/api/'):
        return jsonify({'erro': mensagem}), 413
    flash(mensagem, "error")
    if request.path == '/importar-pdf':
        return redirect(url_for('importar_pdf'))
    if getattr(current_user, 'is_authenticated', False):
        return redirect(primeira_rota_permitida(current_user))
    return redirect(url_for('auth.login'))


_MENSAGENS_API_HTTP = {
    400: 'Requisição inválida.',
    401: 'Autenticação necessária para acessar este recurso.',
    403: 'Acesso negado para este recurso.',
    404: 'Recurso não encontrado.',
    405: 'Método HTTP não permitido para este recurso.',
    429: 'Muitas requisições em sequência. Tente novamente em instantes.',
    500: 'Erro interno ao processar a solicitação.',
    503: 'Serviço temporariamente indisponível.',
}


def _contexto_pagina_erro(codigo: int) -> dict:
    """Define botões seguros na página de erro conforme autenticação, origem (login/cadastro) e permissões."""
    caminho = request.path or ''
    origem_cadastro = caminho.startswith('/cadastro')
    origem_auth = origem_cadastro or caminho.startswith(('/login', '/esqueci-senha', '/redefinir-senha'))

    try:
        autenticado = bool(getattr(current_user, 'is_authenticated', False))
    except Exception:
        autenticado = False

    if not autenticado or origem_auth:
        if origem_cadastro:
            return {
                'codigo': codigo,
                'acao_primaria': {'rotulo': 'Voltar ao Cadastro', 'url': url_for('auth.cadastro')},
                'acao_secundaria': {'rotulo': 'Ir para Login', 'url': url_for('auth.login')},
            }
        return {
            'codigo': codigo,
            'acao_primaria': {'rotulo': 'Voltar ao Login', 'url': url_for('auth.login')},
            'acao_secundaria': {'rotulo': 'Criar Conta', 'url': url_for('auth.cadastro')},
        }

    try:
        destino_inicio = primeira_rota_permitida(current_user)
        pode_dashboard = bool(current_user.tem_permissao('dashboard'))
    except Exception:
        destino_inicio = url_for('auth.login')
        pode_dashboard = False

    url_dash = url_for('dashboard')
    if pode_dashboard and destino_inicio != url_dash:
        acao_secundaria = {'rotulo': 'Abrir Dashboard', 'url': url_dash}
    else:
        acao_secundaria = {'rotulo': 'Ir para Login', 'url': url_for('auth.login')}

    return {
        'codigo': codigo,
        'acao_primaria': {'rotulo': 'Voltar ao Início', 'url': destino_inicio},
        'acao_secundaria': acao_secundaria,
    }


@app.errorhandler(HTTPException)
def erro_http_generico(error: HTTPException):
    """Exibe erro.html com o código HTTP correspondente (ou JSON na API) para qualquer HTTPException."""
    codigo = error.code or 500
    if codigo >= 500:
        app.logger.exception("Erro HTTP %s: %s", codigo, error)
    if request.path.startswith('/api/'):
        mensagem = _MENSAGENS_API_HTTP.get(codigo, f"Erro HTTP {codigo} ao processar a solicitação.")
        resp = make_response(jsonify({'erro': mensagem}), codigo)
    else:
        resp = make_response(render_template('erro.html', **_contexto_pagina_erro(codigo)), codigo)
    if codigo == 405 and getattr(error, 'valid_methods', None):
        resp.headers['Allow'] = ', '.join(sorted(error.valid_methods))
    return resp


@app.errorhandler(500)
def erro_interno_servidor(error):
    app.logger.exception("Erro interno não tratado: %s", error)
    if request.path.startswith('/api/'):
        return jsonify({'erro': _MENSAGENS_API_HTTP[500]}), 500
    return render_template('erro.html', **_contexto_pagina_erro(500)), 500
