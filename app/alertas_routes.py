from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, url_for
from werkzeug.exceptions import HTTPException
from app.admin_service import registrar_log_auditoria
from app.email_alerts import (
    enviar_alerta_laudo,
    montar_resumo_alerta_contexto,
    obter_status_configuracao_email,
)
from app.services import obter_contexto_relatorio
from app.utils import RateLimiterSessao, ler_json_dict


alertas_bp = Blueprint('alertas', __name__)
email_rate_limiter = RateLimiterSessao(max_requisicoes=10, janela_segundos=60)


@alertas_bp.app_context_processor
def injetar_config_alerta_email():
    return {'email_alerta_config': obter_status_configuracao_email()}


def _processar_envio_formulario(codigo_laudo: str):
    """Valida o formulário de alerta, aplica rate limit, dispara o e-mail e redireciona."""
    codigo_limpo = str(codigo_laudo or '').strip()
    if not codigo_limpo:
        flash("Selecione um laudo válido para enviar o alerta por e-mail.", "error")
        return redirect(url_for('dashboard'))

    if not email_rate_limiter.permitir('email'):
        flash("Muitos disparos de e-mail em sequência. Aguarde alguns instantes e tente novamente.", "error")
        return redirect(url_for('ver_relatorio', codigo_laudo=codigo_limpo))

    destinatarios_raw = request.form.get('destinatarios', '').strip()
    anexar_pdf = request.form.get('anexar_pdf') in ('1', 'true', 'on', 'sim')

    try:
        resultado = enviar_alerta_laudo(
            codigo_laudo=codigo_limpo,
            destinatarios_raw=destinatarios_raw or None,
            anexar_pdf=anexar_pdf,
            apenas_se_houver_alerta=False,
        )
        registrar_log_auditoria(
            acao='enviar_alerta_email',
            categoria='operacao',
            detalhes=f"Disparou alerta do laudo '{codigo_limpo}' ({resultado['modo']}).",
        )
        flash(resultado['mensagem'], "success")
    except HTTPException:
        raise
    except ValueError as exc:
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Erro ao enviar alerta por e-mail para o laudo %r.", codigo_limpo)
        flash(
            "Não foi possível enviar o e-mail de alerta no momento. Verifique as credenciais e a conexão de rede.",
            "error",
        )

    return redirect(url_for('ver_relatorio', codigo_laudo=codigo_limpo))


@alertas_bp.route('/alertas/enviar', methods=['POST'])
def enviar_alerta_form():
    codigo_laudo = request.form.get('codigo_laudo', '')
    return _processar_envio_formulario(codigo_laudo)


@alertas_bp.route('/relatorio/<path:codigo_laudo>/enviar-alerta', methods=['POST'])
def enviar_alerta_laudo_rota(codigo_laudo):
    return _processar_envio_formulario(codigo_laudo)


@alertas_bp.route('/relatorio/<path:codigo_laudo>/alerta-preview')
def previsualizar_alerta_email(codigo_laudo):
    contexto = obter_contexto_relatorio(codigo_laudo)
    resumo = montar_resumo_alerta_contexto(contexto, anexar_pdf=True)
    return render_template('email_alerta.html', resumo=resumo)


@alertas_bp.route('/api/alertas/enviar', methods=['POST'])
def api_enviar_alerta():
    """Dispara alertas por JSON com validação CSRF e rate limit por sessão."""
    if not email_rate_limiter.permitir('email'):
        return jsonify({'erro': 'Muitos disparos de e-mail em sequência. Aguarde alguns instantes e tente novamente.'}), 429

    payload = ler_json_dict(request)
    codigo_laudo = str(payload.get('codigo_laudo') or '').strip()
    if not codigo_laudo:
        return jsonify({'erro': "Informe o campo 'codigo_laudo'."}), 400

    destinatarios = payload.get('destinatarios')
    anexar_pdf = bool(payload.get('anexar_pdf', True))
    apenas_se_houver_alerta = bool(payload.get('apenas_se_houver_alerta', False))

    try:
        resultado = enviar_alerta_laudo(
            codigo_laudo=codigo_laudo,
            destinatarios_raw=destinatarios,
            anexar_pdf=anexar_pdf,
            apenas_se_houver_alerta=apenas_se_houver_alerta,
        )
        registrar_log_auditoria(
            acao='enviar_alerta_email',
            categoria='operacao',
            detalhes=f"Disparou alerta via API do laudo '{codigo_laudo}' ({resultado['modo']}).",
        )
        return jsonify({
            'sucesso': resultado['sucesso'],
            'enviado': resultado['enviado'],
            'modo': resultado['modo'],
            'destinatarios': resultado['destinatarios'],
            'assunto': resultado['assunto'],
            'anexou_pdf': resultado['anexou_pdf'],
            'mensagem': resultado['mensagem'],
            'severidade': resultado['resumo']['severidade'],
            'total_nao_conformidades_p2': resultado['resumo']['total_p2'],
            'total_alertas_rio': resultado['resumo']['total_rio_critico'],
            'total_atencao_rio': resultado['resumo']['total_rio_atencao'],
        }), 200
    except HTTPException:
        raise
    except ValueError as exc:
        return jsonify({'erro': str(exc)}), 400
    except Exception:
        current_app.logger.exception("Erro na API de envio de alerta para o laudo %r.", codigo_laudo)
        return jsonify({'erro': "Não foi possível enviar o e-mail de alerta no momento."}), 502
