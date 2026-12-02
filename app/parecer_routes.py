import io
import re
from flask import Blueprint, current_app, flash, jsonify, redirect, send_file, url_for
from werkzeug.exceptions import HTTPException
from app.ia_routes import ia_rate_limiter
from app.parecer_service import (
    gerar_parecer_ia,
    gerar_parecer_preliminar_contexto,
    gerar_parecer_preliminar_por_codigo,
    gerar_parecer_preliminar_resultado,
    obter_status_configuracao_ia,
)
from app.utils import sanitizar_slug_arquivo


parecer_bp = Blueprint('parecer', __name__)


def _obter_parecer_para_template(
    laudo=None,
    medicoes_p2=None,
    eficiencias=None,
    alertas=None,
    impactos_rio=None,
    data_emissao=None,
    resultado=None,
) -> dict | None:
    """Constrói o parecer técnico preliminar para exibição no partial _parecer_preliminar.html."""
    try:
        if laudo is not None:
            return gerar_parecer_preliminar_contexto({
                'laudo': laudo,
                'medicoes_p2': medicoes_p2 or [],
                'eficiencias': eficiencias or [],
                'alertas': alertas or [],
                'impactos_rio': impactos_rio or [],
                'data_emissao': data_emissao,
            })
        if resultado is not None:
            return gerar_parecer_preliminar_resultado(resultado)
    except Exception:
        current_app.logger.exception("Erro ao gerar parecer preliminar automático para o template.")
    return None


@parecer_bp.app_context_processor
def injetar_helpers_parecer():
    """Disponibiliza geração do parecer preliminar e metadados seguros de IA aos templates."""
    return {
        'obter_parecer_preliminar': _obter_parecer_para_template,
        'parecer_ia_config': obter_status_configuracao_ia(),
    }


@parecer_bp.route('/relatorio/<path:codigo_laudo>/parecer-txt')
def baixar_parecer_txt(codigo_laudo):
    """Exporta o parecer técnico preliminar em formato .txt diretamente da memória."""
    parecer = gerar_parecer_preliminar_por_codigo(codigo_laudo)
    codigo_seguro = sanitizar_slug_arquivo(parecer['codigo_laudo'], fallback='laudo')
    data_limpa = re.sub(r'[^0-9]', '', str(parecer['data_coleta_str'])) or 'data'
    nome_arquivo = f"parecer_preliminar_{codigo_seguro}_{data_limpa}.txt"

    buf = io.BytesIO(parecer['texto_completo'].encode('utf-8'))
    buf.seek(0)
    return send_file(
        buf,
        mimetype='text/plain; charset=utf-8',
        as_attachment=True,
        download_name=nome_arquivo,
    )


@parecer_bp.route('/relatorio/<path:codigo_laudo>/parecer-ia', methods=['POST'])
def gerar_parecer_ia_rota(codigo_laudo):
    """Aprimora o parecer preliminar de um laudo via provedor de IA configurado no .env."""
    if not ia_rate_limiter.permitir('ia'):
        flash("Muitas solicitações de IA em sequência. Aguarde alguns instantes e tente novamente.", "error")
        return redirect(url_for('ver_relatorio', codigo_laudo=codigo_laudo))

    try:
        dados_ia = gerar_parecer_ia(codigo_laudo)
        flash(
            f"Análise narrativa complementar gerada com sucesso via IA ({dados_ia['modelo']}).",
            "success",
        )
    except HTTPException:
        raise
    except ValueError as exc:
        flash(str(exc), "error")
    except RuntimeError as exc:
        current_app.logger.warning("Falha controlada ao gerar parecer IA para %r: %s", codigo_laudo, exc)
        flash(str(exc), "error")
    except Exception:
        current_app.logger.exception("Erro ao gerar parecer complementar via IA para %r.", codigo_laudo)
        flash(
            "Não foi possível consultar a API de IA no momento. O parecer técnico automático permanece disponível.",
            "error",
        )
    return redirect(url_for('ver_relatorio', codigo_laudo=codigo_laudo))


@parecer_bp.route('/api/relatorio/<path:codigo_laudo>/parecer')
def api_obter_parecer(codigo_laudo):
    """Retorna o parecer técnico preliminar estruturado em JSON para o laudo informado."""
    parecer = gerar_parecer_preliminar_por_codigo(codigo_laudo)
    return jsonify(parecer), 200
