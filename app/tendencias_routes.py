from flask import Blueprint, jsonify, render_template, request
from app.tendencias_service import obter_dados_tendencias


tendencias_bp = Blueprint('tendencias', __name__)


@tendencias_bp.route('/tendencias')
def tendencias():
    """Exibe a aba de Tendências Históricas e Previsões com gráficos Chart.js e radar de risco."""
    parametro_p2 = request.args.get('parametro', '')
    parametro_rio = request.args.get('parametro_rio', '')
    horizonte = request.args.get('horizonte', 3)
    dados = obter_dados_tendencias(
        parametro_p2=parametro_p2,
        parametro_rio=parametro_rio,
        horizonte=horizonte,
    )
    return render_template('tendencias.html', dados=dados)


@tendencias_bp.route('/api/tendencias')
def api_tendencias():
    """Endpoint JSON interativo para atualizar tendências, previsões e gráficos sem recarregar."""
    parametro_p2 = request.args.get('parametro', '')
    parametro_rio = request.args.get('parametro_rio', '')
    horizonte = request.args.get('horizonte', 3)
    dados = obter_dados_tendencias(
        parametro_p2=parametro_p2,
        parametro_rio=parametro_rio,
        horizonte=horizonte,
    )
    return jsonify(dados), 200
