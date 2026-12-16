document.addEventListener('DOMContentLoaded', () => {
    const configEl = document.getElementById('dashboard-config');
    if (!configEl) return;

    const dadosIniciais = JSON.parse(configEl.dataset.dados);
    const urlApiDashboard = configEl.dataset.apiUrl;
    const urlRelatorioBase = configEl.dataset.relatorioUrl;

    let chartConformidade = null;
    let chartEficiencia = null;
    let chartRio = null;
    let chartParametro = null;
    let chartRanking = null;

    function escaparHtml(texto) {
        const div = document.createElement('div');
        div.textContent = texto === null || texto === undefined ? '' : String(texto);
        return div.innerHTML;
    }

    /**
     * Atualiza os cartões de KPI e os painéis de alertas (P2 e Rio Piracicaba)
     * com base nos dados filtrados retornados pela API.
     */
    function atualizarKpisEListas(dados) {
        const k = dados.kpis;
        document.getElementById('kpi-taxa-conformidade').textContent = k.taxa_conformidade_pct !== null ? `${k.taxa_conformidade_pct.toFixed(1)}%` : '--';
        document.getElementById('kpi-barra-conformidade').style.width = `${k.taxa_conformidade_pct !== null ? k.taxa_conformidade_pct : 0}%`;
        document.getElementById('kpi-sub-conformidade').textContent = `${k.total_conformes_p2} de ${k.total_avaliadas_p2} parâmetros em P2`;

        const cardNconf = document.getElementById('card-kpi-nconf');
        if (cardNconf) {
            cardNconf.classList.toggle('border-rose-300', k.total_nao_conformes_p2 > 0);
            cardNconf.classList.toggle('bg-rose-50/20', k.total_nao_conformes_p2 > 0);
        }
        const elNconf = document.getElementById('kpi-nao-conformes');
        elNconf.textContent = k.total_nao_conformes_p2;
        elNconf.className = `telemetry-value ${k.total_nao_conformes_p2 > 0 ? 'text-rose-600' : 'text-emerald-600'}`;

        const cardRio = document.getElementById('card-kpi-rio');
        if (cardRio) {
            const temImpacto = k.total_alertas_rio > 0;
            const temSoAtencao = !temImpacto && k.total_atencao_rio > 0;
            cardRio.classList.toggle('border-rose-300', temImpacto);
            cardRio.classList.toggle('bg-rose-50/20', temImpacto);
            cardRio.classList.toggle('border-amber-300', temSoAtencao);
            cardRio.classList.toggle('bg-amber-50/20', temSoAtencao);
        }
        const elRio = document.getElementById('kpi-alertas-rio');
        elRio.textContent = k.total_alertas_rio;
        elRio.className = `telemetry-value ${k.total_alertas_rio > 0 ? 'text-rose-600' : (k.total_atencao_rio > 0 ? 'text-amber-600' : 'text-emerald-600')}`;
        document.getElementById('kpi-sub-rio').textContent = `${k.total_atencao_rio} ponto(s) em atenção (>= 20% ou novo aporte)`;

        document.getElementById('kpi-eficiencia-dbo').textContent = k.eficiencia_media_dbo !== null ? `${k.eficiencia_media_dbo.toFixed(1)}%` : '--';
        const dqoTxt = k.eficiencia_media_dqo !== null ? `${k.eficiencia_media_dqo.toFixed(1)}%` : '--';
        const sstTxt = k.eficiencia_media_sst !== null ? `${k.eficiencia_media_sst.toFixed(1)}%` : '--';
        document.getElementById('kpi-sub-eficiencia').textContent = `DQO: ${dqoTxt} | SST: ${sstTxt}`;

        const badgeAlertasP2 = document.getElementById('badge-count-alertas-p2');
        badgeAlertasP2.textContent = `${dados.alertas_p2.length} alerta(s)`;
        badgeAlertasP2.className = `stamp-badge ${dados.alertas_p2.length > 0 ? 'stamp-violacao' : 'stamp-conforme'}`;
        const boxAlertas = document.getElementById('lista-alertas-p2');
        if (dados.alertas_p2.length === 0) {
            boxAlertas.innerHTML = `<div class="py-8 text-center text-xs font-mono text-emerald-700 bg-emerald-50/50 border border-emerald-200 rounded-lg">Nenhuma não conformidade detectada em P2 no período selecionado.</div>`;
        } else {
            boxAlertas.innerHTML = dados.alertas_p2.map(a => {
                const link = urlRelatorioBase.replace('__COD__', encodeURIComponent(a.codigo_laudo));
                return `
                <div class="bg-rose-50/40 border border-rose-200 rounded-lg p-3 text-xs">
                    <div class="flex items-center justify-between gap-2">
                        <div class="flex items-center flex-wrap gap-1.5">
                            <span class="font-mono font-bold text-rose-800">${escaparHtml(a.campanha_mes)}</span>
                            <span class="text-slate-300">|</span>
                            <strong class="text-slate-900">${escaparHtml(a.parametro)}</strong>
                            <span class="font-mono text-[11px] text-rose-700">(${escaparHtml(a.norma_violada)})</span>
                        </div>
                        <a href="${link}" class="text-[11px] font-mono text-[#0284C7] hover:underline shrink-0">Abrir Parecer</a>
                    </div>
                    <p class="mt-1 text-[11px] font-mono text-slate-700 leading-relaxed">${escaparHtml(a.alerta)}</p>
                </div>`;
            }).join('');
        }

        const badgeRio = document.getElementById('badge-count-rio');
        badgeRio.textContent = `${dados.investigacoes_rio.length} ocorrência(s)`;
        badgeRio.className = `stamp-badge ${dados.investigacoes_rio.length > 0 ? 'stamp-atencao' : 'stamp-conforme'}`;
        const boxRio = document.getElementById('lista-investigacoes-rio');
        if (dados.investigacoes_rio.length === 0) {
            boxRio.innerHTML = `<div class="py-8 text-center text-xs font-mono text-emerald-700 bg-emerald-50/50 border border-emerald-200 rounded-lg">Nenhum impacto ou desvio significativo no Rio Piracicaba no período selecionado.</div>`;
        } else {
            boxRio.innerHTML = dados.investigacoes_rio.map(r => {
                const link = urlRelatorioBase.replace('__COD__', encodeURIComponent(r.codigo_laudo));
                const isImpacto = r.status_rio === 'Alerta de Impacto';
                return `
                <div class="rounded-lg p-3 text-xs border ${isImpacto ? 'bg-rose-50/40 border-rose-200' : 'bg-amber-50/40 border-amber-200'}">
                    <div class="flex items-center justify-between gap-2">
                        <div class="flex items-center flex-wrap gap-1.5">
                            <span class="font-mono font-bold text-slate-900">${escaparHtml(r.campanha_mes)}</span>
                            <span class="text-slate-300">|</span>
                            <strong class="text-slate-900">${escaparHtml(r.parametro)}</strong>
                            <span class="stamp-badge ${isImpacto ? 'stamp-violacao' : 'stamp-atencao'}">${escaparHtml(r.status_rio)}</span>
                        </div>
                        <a href="${link}" class="text-[11px] font-mono text-[#0284C7] hover:underline shrink-0">Abrir Parecer</a>
                    </div>
                    <p class="mt-1 text-[11px] font-mono text-slate-700 leading-relaxed">${escaparHtml(r.alerta_impacto)}</p>
                </div>`;
            }).join('');
        }

        const campanhaSel = dados.filtros.campanha_selecionada;
        const tabelaCampanhas = document.getElementById('tabela-dashboard-campanhas');
        const inputBusca = document.querySelector('[data-table-filter="tabela-dashboard-campanhas"]');
        const termoBusca = inputBusca ? inputBusca.value.trim().toLowerCase() : '';
        let visiveisCampanha = 0;

        if (tabelaCampanhas) {
            tabelaCampanhas.querySelectorAll('tbody tr[data-codigo-laudo]').forEach(tr => {
                const correspondeCampanha = campanhaSel === 'todas' || tr.dataset.codigoLaudo === campanhaSel;
                tr.dataset.campanhaHidden = correspondeCampanha ? 'false' : 'true';
                if (correspondeCampanha) visiveisCampanha += 1;
                const correspondeBusca = !termoBusca || (tr.textContent || '').toLowerCase().includes(termoBusca);
                tr.style.display = (correspondeCampanha && correspondeBusca) ? '' : 'none';
            });
        }

        const badgeCampanhas = document.getElementById('badge-count-campanhas');
        if (badgeCampanhas) {
            badgeCampanhas.textContent = `${visiveisCampanha} ${visiveisCampanha === 1 ? 'campanha' : 'campanhas'}`;
        }
    }

    /**
     * Cria ou recria os cinco gráficos do dashboard em Chart.js
     * (conformidade em P2, eficiência da ETE, comparativo do rio, série histórica e ranking).
     */
    function renderizarGraficos(dados) {
        const g = dados.graficos;
        if (!g || !g.conformidade_rosca) return;

        const fonteMono = "'JetBrains Mono', monospace";

        if (chartConformidade) chartConformidade.destroy();
        chartConformidade = new Chart(document.getElementById('chartConformidade'), {
            type: 'doughnut',
            data: {
                labels: g.conformidade_rosca.labels,
                datasets: [{
                    data: g.conformidade_rosca.valores,
                    backgroundColor: ['#047857', '#b91c1c', '#94a3b8', '#f59e0b'].slice(0, g.conformidade_rosca.labels.length),
                    borderColor: '#ffffff',
                    borderWidth: 2,
                    hoverOffset: 4
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                cutout: '66%',
                plugins: {
                    legend: {
                        position: 'bottom',
                        labels: {
                            font: { family: fonteMono, size: 11 },
                            padding: 14,
                            usePointStyle: true
                        }
                    }
                }
            }
        });

        if (chartEficiencia) chartEficiencia.destroy();
        const mesesEf = g.eficiencia_temporal.meses;
        const linhaMeta = mesesEf.map(() => g.eficiencia_temporal.meta_dbo);

        chartEficiencia = new Chart(document.getElementById('chartEficiencia'), {
            type: 'line',
            data: {
                labels: mesesEf,
                datasets: [
                    {
                        label: 'DBO5,20 (%)',
                        data: g.eficiencia_temporal.series['DBO5,20'],
                        borderColor: '#0284C7',
                        backgroundColor: 'rgba(2, 132, 199, 0.12)',
                        borderWidth: 2.5,
                        tension: 0.25,
                        fill: true,
                        pointRadius: 4
                    },
                    {
                        label: 'DQO (%)',
                        data: g.eficiencia_temporal.series['DQO'],
                        borderColor: '#475569',
                        backgroundColor: 'rgba(71, 85, 105, 0.08)',
                        borderWidth: 2,
                        tension: 0.25,
                        pointRadius: 3
                    },
                    {
                        label: 'SST (%)',
                        data: g.eficiencia_temporal.series['Sólidos Suspensos Totais'],
                        borderColor: '#047857',
                        backgroundColor: 'rgba(4, 120, 87, 0.08)',
                        borderWidth: 2,
                        tension: 0.25,
                        pointRadius: 3
                    },
                    {
                        label: 'Meta Legal DBO (60%)',
                        data: linhaMeta,
                        borderColor: '#b91c1c',
                        borderWidth: 1.5,
                        borderDash: [6, 4],
                        pointRadius: 0,
                        fill: false
                    }
                ]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                scales: {
                    y: {
                        suggestedMin: 0,
                        suggestedMax: 100,
                        ticks: {
                            font: { family: fonteMono, size: 11 },
                            callback: val => val + '%'
                        },
                        grid: { color: 'rgba(148, 163, 184, 0.15)' }
                    },
                    x: {
                        ticks: { font: { family: fonteMono, size: 11 } },
                        grid: { display: false }
                    }
                },
                plugins: {
                    legend: {
                        position: 'bottom',
                        labels: { font: { family: fonteMono, size: 11 }, usePointStyle: true }
                    }
                }
            }
        });

        const rio = g.rio_comparativo;
        document.getElementById('subtitulo-rio-chart').textContent = `Campanha ${rio.campanha_mes} (${rio.codigo_laudo})`;
        const rioVazio = document.getElementById('rio-chart-vazio');
        const rioWrap = document.getElementById('rio-chart-wrap');
        if (chartRio) {
            chartRio.destroy();
            chartRio = null;
        }
        if (!rio.parametros || rio.parametros.length === 0) {
            if (rioVazio) rioVazio.classList.remove('hidden');
            if (rioWrap) rioWrap.classList.add('hidden');
        } else {
            if (rioVazio) rioVazio.classList.add('hidden');
            if (rioWrap) rioWrap.classList.remove('hidden');
            chartRio = new Chart(document.getElementById('chartRio'), {
                type: 'bar',
                data: {
                    labels: rio.parametros,
                    datasets: [
                        {
                            label: 'Montante (P3)',
                            data: rio.montante_p3,
                            backgroundColor: 'rgba(100, 116, 139, 0.65)',
                            borderRadius: 4
                        },
                        {
                            label: 'Jusante (P4)',
                            data: rio.jusante_p4,
                            backgroundColor: rio.status.map(st => st === 'Alerta de Impacto' ? '#b91c1c' : (st === 'Atenção' ? '#b45309' : '#0284C7')),
                            borderRadius: 4
                        }
                    ]
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    scales: {
                        y: {
                            beginAtZero: true,
                            ticks: { font: { family: fonteMono, size: 11 } },
                            grid: { color: 'rgba(148, 163, 184, 0.15)' }
                        },
                        x: {
                            ticks: { font: { family: fonteMono, size: 10 } },
                            grid: { display: false }
                        }
                    },
                    plugins: {
                        legend: {
                            position: 'bottom',
                            labels: { font: { family: fonteMono, size: 11 }, usePointStyle: true }
                        },
                        tooltip: {
                            callbacks: {
                                afterLabel: (ctx) => {
                                    const idx = ctx.dataIndex;
                                    const un = rio.unidades[idx] || '';
                                    const st = rio.status[idx] || 'Normal';
                                    const lMax = rio.limites_max[idx];
                                    const lMin = rio.limites_min[idx];
                                    let limTxt = '';
                                    if (lMin !== null && lMax !== null) {
                                        limTxt = ` | Classe 2: ${lMin} a ${lMax}`;
                                    } else if (lMax !== null) {
                                        limTxt = ` | Classe 2 <= ${lMax}`;
                                    } else if (lMin !== null) {
                                        limTxt = ` | Classe 2 >= ${lMin}`;
                                    }
                                    return `Unidade: ${un} | Status: ${st}${limTxt}`;
                                }
                            }
                        }
                    }
                }
            });
        }

        const ep = g.evolucao_parametro_p2;
        document.getElementById('titulo-param-chart').textContent = `Série Histórica em P2: ${ep.parametro || 'Nenhum parâmetro em P2'}`;
        document.getElementById('subtitulo-param-chart').textContent = `Norma aplicada: ${ep.norma_restritiva}`;
        const badgeLim = document.getElementById('badge-limite-param');
        if (ep.limite_max_restritivo !== null && ep.limite_min_restritivo !== null) {
            badgeLim.textContent = `Faixa ${ep.limite_min_restritivo} a ${ep.limite_max_restritivo} ${ep.unidade}`;
        } else if (ep.limite_max_restritivo !== null) {
            badgeLim.textContent = `Teto ${ep.limite_max_estrito ? '<' : '<='} ${ep.limite_max_restritivo} ${ep.unidade}`;
        } else if (ep.limite_min_restritivo !== null) {
            badgeLim.textContent = `Mínimo >= ${ep.limite_min_restritivo} ${ep.unidade}`;
        } else {
            badgeLim.textContent = 'Monitoramento';
        }

        const datasetsParam = [
            {
                label: `Tratado P2 (${ep.unidade})`,
                data: ep.valores_p2,
                borderColor: '#0284C7',
                backgroundColor: 'rgba(2, 132, 199, 0.12)',
                borderWidth: 2.5,
                tension: 0.25,
                fill: true,
                pointRadius: 4
            }
        ];

        if (ep.limite_max_restritivo !== null) {
            datasetsParam.push({
                label: `Limite Máximo (${ep.limite_max_restritivo} ${ep.unidade})`,
                data: ep.meses.map(() => ep.limite_max_restritivo),
                borderColor: '#b91c1c',
                borderWidth: 1.5,
                borderDash: [6, 4],
                pointRadius: 0,
                fill: false
            });
        }

        if (ep.limite_min_restritivo !== null) {
            datasetsParam.push({
                label: `Limite Mínimo (${ep.limite_min_restritivo} ${ep.unidade})`,
                data: ep.meses.map(() => ep.limite_min_restritivo),
                borderColor: '#b45309',
                borderWidth: 1.5,
                borderDash: [6, 4],
                pointRadius: 0,
                fill: false
            });
        }

        if (chartParametro) chartParametro.destroy();
        chartParametro = new Chart(document.getElementById('chartParametro'), {
            type: 'line',
            data: {
                labels: ep.meses,
                datasets: datasetsParam
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                scales: {
                    y: {
                        beginAtZero: true,
                        ticks: { font: { family: fonteMono, size: 11 } },
                        grid: { color: 'rgba(148, 163, 184, 0.15)' }
                    },
                    x: {
                        ticks: { font: { family: fonteMono, size: 11 } },
                        grid: { display: false }
                    }
                },
                plugins: {
                    legend: {
                        position: 'bottom',
                        labels: { font: { family: fonteMono, size: 11 }, usePointStyle: true }
                    }
                }
            }
        });

        const rank = g.nao_conformidades_por_parametro || { parametros: [], contagens: [] };
        const rankVazio = document.getElementById('ranking-vazio');
        const rankWrap = document.getElementById('ranking-chart-wrap');
        const badgeRank = document.getElementById('badge-count-ranking');

        if (chartRanking) {
            chartRanking.destroy();
            chartRanking = null;
        }

        if (rank.parametros.length === 0) {
            if (rankVazio) rankVazio.classList.remove('hidden');
            if (rankWrap) rankWrap.classList.add('hidden');
            if (badgeRank) {
                badgeRank.textContent = 'Sem violações';
                badgeRank.className = 'stamp-badge stamp-conforme';
            }
        } else {
            if (rankVazio) rankVazio.classList.add('hidden');
            if (rankWrap) rankWrap.classList.remove('hidden');
            if (badgeRank) {
                badgeRank.textContent = `${rank.parametros.length} parâmetro(s)`;
                badgeRank.className = 'stamp-badge stamp-violacao';
            }
            chartRanking = new Chart(document.getElementById('chartRankingViolacoes'), {
                type: 'bar',
                data: {
                    labels: rank.parametros,
                    datasets: [{
                        label: 'Ocorrências de Não Conformidade',
                        data: rank.contagens,
                        backgroundColor: 'rgba(185, 28, 28, 0.82)',
                        borderRadius: 4
                    }]
                },
                options: {
                    indexAxis: 'y',
                    responsive: true,
                    maintainAspectRatio: false,
                    scales: {
                        x: {
                            beginAtZero: true,
                            ticks: { stepSize: 1, precision: 0, font: { family: fonteMono, size: 11 } },
                            grid: { color: 'rgba(148, 163, 184, 0.15)' }
                        },
                        y: {
                            ticks: { font: { family: fonteMono, size: 11 } },
                            grid: { display: false }
                        }
                    },
                    plugins: {
                        legend: { display: false }
                    }
                }
            });
        }
    }

    let dashboardAbortCtrl = null;
    let dashboardReqSeq = 0;

    /**
     * Consulta a rota JSON do dashboard com os filtros selecionados
     * e atualiza indicadores, listas e gráficos sem recarregar a página.
     * Cancela requisições anteriores em voo para evitar condição de corrida.
     */
    async function recarregarDashboard() {
        const campanha = document.getElementById('filtro-campanha').value;
        const parametro = document.getElementById('filtro-parametro').value;
        const params = new URLSearchParams({ campanha, parametro });
        const alertaErro = document.getElementById('dashboard-api-erro');
        const textoErro = document.getElementById('dashboard-api-erro-texto');
        const inicio = Date.now();

        if (dashboardAbortCtrl) {
            dashboardAbortCtrl.abort();
        }
        dashboardAbortCtrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
        const seqAtual = ++dashboardReqSeq;

        if (alertaErro) alertaErro.classList.add('hidden');
        if (window.FluensLoader) window.FluensLoader.show();
        try {
            const resp = await fetch(`${urlApiDashboard}?${params.toString()}`, {
                signal: dashboardAbortCtrl ? dashboardAbortCtrl.signal : undefined
            });
            if (!resp.ok) {
                throw new Error(`HTTP ${resp.status}`);
            }
            const novosDados = await resp.json();
            if (seqAtual !== dashboardReqSeq) return;
            if (!novosDados.possui_dados) {
                window.location.reload();
                return;
            }
            atualizarKpisEListas(novosDados);
            renderizarGraficos(novosDados);
        } catch (err) {
            if (err && err.name === 'AbortError') return;
            if (seqAtual !== dashboardReqSeq) return;
            console.error('Erro ao atualizar dashboard:', err);
            if (textoErro) {
                textoErro.textContent = 'Não foi possível atualizar os indicadores do dashboard. Verifique se o servidor está ativo e tente novamente.';
            }
            if (alertaErro) alertaErro.classList.remove('hidden');
        } finally {
            if (seqAtual === dashboardReqSeq && window.FluensLoader) {
                const restante = Math.max(0, 180 - (Date.now() - inicio));
                setTimeout(() => {
                    if (seqAtual === dashboardReqSeq) window.FluensLoader.hide(true);
                }, restante);
            }
        }
    }

    const barraConf = document.getElementById('kpi-barra-conformidade');
    if (barraConf && barraConf.dataset.width) {
        barraConf.style.width = `${barraConf.dataset.width}%`;
    }
    renderizarGraficos(dadosIniciais);
    document.getElementById('filtro-campanha').addEventListener('change', recarregarDashboard);
    document.getElementById('filtro-parametro').addEventListener('change', recarregarDashboard);
});
