from flask import Blueprint, current_app, jsonify, redirect, render_template, request, url_for
from werkzeug.exceptions import HTTPException
from app.ia_service import (
    gerar_diagnostico_executivo_ia,
    limpar_historico_chat,
    listar_historico_chat,
    obter_status_ia,
    responder_pergunta_ambiental_ia,
)
from app.services import listar_laudos_sessao
from app.utils import RateLimiterSessao


ia_bp = Blueprint('ia', __name__)
ia_rate_limiter = RateLimiterSessao(max_requisicoes=20, janela_segundos=60)


@ia_bp.app_context_processor
def injetar_config_ia():
    """Disponibiliza metadados seguros da configuração de IA nos templates."""
    return {'ia_config': obter_status_ia()}


@ia_bp.route('/assistente-ia')
def assistente_ia():
    """Exibe a página interativa do Assistente IA Ambiental conectado aos laudos da sessão."""
    campanhas = listar_laudos_sessao(ordem_desc=True)
    campanha_selecionada = request.args.get('campanha', 'todas')
    codigos_validos = {c.codigo_laudo for c in campanhas}
    if campanha_selecionada != 'todas' and campanha_selecionada not in codigos_validos:
        campanha_selecionada = 'todas'
    historico = listar_historico_chat()
    return render_template(
        'assistente_ia.html',
        campanhas=campanhas,
        campanha_selecionada=campanha_selecionada,
        historico=historico,
    )


@ia_bp.route('/api/ia/status')
def api_ia_status():
    """Retorna o status seguro da integração de IA (provedor, modelo e disponibilidade)."""
    return jsonify(obter_status_ia()), 200


@ia_bp.route('/api/ia/perguntar', methods=['POST'])
def api_ia_perguntar():
    """Responde perguntas livres sobre os laudos da sessão via IA (protegido por CSRF e rate limit)."""
    if not ia_rate_limiter.permitir('ia'):
        return jsonify({'erro': 'Muitas consultas em sequência. Aguarde alguns instantes e tente novamente.'}), 429

    payload = request.get_json(silent=True) or {}
    pergunta = payload.get('pergunta', '')
    codigo_laudo = payload.get('codigo_laudo', 'todas')
    try:
        resultado = responder_pergunta_ambiental_ia(pergunta=pergunta, codigo_laudo=codigo_laudo)
        return jsonify({'sucesso': True, **resultado}), 200
    except HTTPException:
        raise
    except ValueError as exc:
        return jsonify({'erro': str(exc)}), 400
    except RuntimeError as exc:
        current_app.logger.warning("Falha controlada ao consultar IA em /api/ia/perguntar: %s", exc)
        return jsonify({'erro': str(exc)}), 502
    except Exception:
        current_app.logger.exception("Erro inesperado ao consultar IA em /api/ia/perguntar.")
        return jsonify({'erro': 'Não foi possível consultar a IA no momento.'}), 502


@ia_bp.route('/api/ia/diagnostico', methods=['POST'])
def api_ia_diagnostico():
    """Gera um diagnóstico executivo consolidado das campanhas carregadas na sessão."""
    if not ia_rate_limiter.permitir('ia'):
        return jsonify({'erro': 'Muitas solicitações em sequência. Aguarde alguns instantes e tente novamente.'}), 429

    payload = request.get_json(silent=True) or {}
    codigo_laudo = payload.get('codigo_laudo', 'todas')
    try:
        resultado = gerar_diagnostico_executivo_ia(codigo_laudo=codigo_laudo)
        return jsonify({'sucesso': True, **resultado}), 200
    except HTTPException:
        raise
    except ValueError as exc:
        return jsonify({'erro': str(exc)}), 400
    except RuntimeError as exc:
        current_app.logger.warning("Falha controlada ao gerar diagnóstico via IA: %s", exc)
        return jsonify({'erro': str(exc)}), 502
    except Exception:
        current_app.logger.exception("Erro inesperado ao gerar diagnóstico consolidado via IA.")
        return jsonify({'erro': 'Não foi possível gerar o diagnóstico com IA no momento.'}), 502


@ia_bp.route('/api/ia/limpar', methods=['POST'])
def api_ia_limpar():
    """Limpa o histórico de conversa do Assistente IA na sessão atual."""
    limpar_historico_chat()
    if request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify({'sucesso': True}), 200
    return redirect(url_for('ia.assistente_ia'))
