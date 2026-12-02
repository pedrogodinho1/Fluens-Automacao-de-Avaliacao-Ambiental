document.addEventListener('DOMContentLoaded', function () {
    const configEl = document.getElementById('tendencias-config');
    if (!configEl || typeof Chart === 'undefined') return;

    let dadosAtuais = {};
    try {
        dadosAtuais = JSON.parse(configEl.dataset.dados || '{}');
    } catch (_err) {
        return;
    }

    const apiUrl = configEl.dataset.apiUrl || '/api/tendencias';
    const selP2 = document.getElementById('tend-filtro-p2');
    const selRio = document.getElementById('tend-filtro-rio');
    const selHorizonte = document.getElementById('tend-filtro-horizonte');
    const erroBanner = document.getElementById('tendencias-api-erro');
    const erroTexto = document.getElementById('tendencias-api-erro-texto');

    let chartP2 = null;
    let chartEf = null;
    let chartRio = null;
    let tendenciasAbortCtrl = null;
    let tendenciasReqSeq = 0;

    /**
     * Formata variações numéricas com sinal preservando casas decimais
     * adicionais para metais-traço (como Mercúrio e Fenóis).
     */
    function formatarSlope(valor) {
        if (valor === null || valor === undefined || Number.isNaN(Number(valor))) {
            return '--';
        }
        const num = Number(valor);
        if (!Number.isFinite(num)) return '--';
        if (num === 0) return '+0.00';
        const sinal = num > 0 ? '+' : '';
        const abs = Math.abs(num);
        if (abs < 0.001) {
            return `${sinal}${num.toFixed(4).replace(/0+$/, '').replace(/\.$/, '')}`;
        }
        if (abs < 0.01) {
            return `${sinal}${num.toFixed(3)}`;
        }
        return `${sinal}${num.toFixed(2)}`;
    }

    /**
     * Une o último ponto histórico válido ao primeiro ponto projetado
     * para evitar lacuna visual entre a curva real e a curva prevista.
     */
    function serieConectada(historico, previsoes) {
        const histLen = historico.length;
        const futLen = previsoes.length;
        const arrHist = historico.concat(new Array(futLen).fill(null));
        const arrPrev = new Array(histLen).fill(null).concat(previsoes);
        for (let i = histLen - 1; i >= 0; i--) {
            if (historico[i] !== null && historico[i] !== undefined) {
                arrPrev[i] = historico[i];
                break;
            }
        }
        return { arrHist, arrPrev };
    }

    function linhaConstante(tamanho, valor) {
        return new Array(tamanho).fill(valor);
    }

    /**
     * Renderiza o gráfico de tendência e projeção do parâmetro selecionado em P2
     * com faixa de predição (~80%) e linhas dos limites legais aplicáveis.
     */
    function renderizarGraficoP2(dados) {
        const canvas = document.getElementById('grafico-tendencia-p2');
        if (!canvas || !dados.serie_p2 || !dados.serie_p2.rotulos_todos) return;

        const s = dados.serie_p2;
        const reg = s.regressao || {};
        const labels = s.rotulos_todos;
        const hist = s.valores_historico || [];
        const prev = reg.previsoes || [];
        const { arrHist, arrPrev } = serieConectada(hist, prev);

        const histLen = hist.length;
        const bandaInf = new Array(histLen).fill(null).concat(reg.banda_inferior || []);
        const bandaSup = new Array(histLen).fill(null).concat(reg.banda_superior || []);

        const datasets = [
            {
                label: 'Faixa Superior (~80%)',
                data: bandaSup,
                borderColor: 'rgba(151, 30, 132, 0.18)',
                backgroundColor: 'rgba(151, 30, 132, 0.09)',
                borderWidth: 1,
                pointRadius: 0,
                fill: '+1',
                tension: 0.2,
            },
            {
                label: 'Faixa Inferior (~80%)',
                data: bandaInf,
                borderColor: 'rgba(151, 30, 132, 0.18)',
                borderWidth: 1,
                pointRadius: 0,
                fill: false,
                tension: 0.2,
            },
            {
                label: `Histórico Real P2 (${s.unidade})`,
                data: arrHist,
                borderColor: '#971E84',
                backgroundColor: '#971E84',
                borderWidth: 2.5,
                pointRadius: 4,
                pointHoverRadius: 6,
                tension: 0.2,
            },
            {
                label: `Previsão Tendência (${s.unidade})`,
                data: arrPrev,
                borderColor: '#7c3aed',
                backgroundColor: '#7c3aed',
                borderDash: [6, 5],
                borderWidth: 2.5,
                pointRadius: 4,
                pointStyle: 'rectRot',
                tension: 0.2,
            },
        ];

        if (s.limite_max !== null && s.limite_max !== undefined) {
            datasets.push({
                label: `Limite Máx. Legal (${s.limite_max} ${s.unidade})`,
                data: linhaConstante(labels.length, s.limite_max),
                borderColor: '#dc2626',
                borderDash: [4, 4],
                borderWidth: 1.8,
                pointRadius: 0,
                fill: false,
            });
        }
        if (s.limite_min !== null && s.limite_min !== undefined) {
            datasets.push({
                label: `Limite Mín. Legal (${s.limite_min} ${s.unidade})`,
                data: linhaConstante(labels.length, s.limite_min),
                borderColor: '#d97706',
                borderDash: [4, 4],
                borderWidth: 1.8,
                pointRadius: 0,
                fill: false,
            });
        }

        if (chartP2) chartP2.destroy();
        chartP2 = new Chart(canvas, {
            type: 'line',
            data: { labels, datasets },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                interaction: { mode: 'index', intersect: false },
                plugins: {
                    legend: {
                        position: 'bottom',
                        labels: {
                            boxWidth: 12,
                            font: { size: 11 },
                            filter: (item) => !item.text.startsWith('Faixa Inferior'),
                        },
                    },
                },
                scales: {
                    y: { beginAtZero: true, grid: { color: 'rgba(148, 163, 184, 0.16)' } },
                    x: { grid: { display: false } },
                },
            },
        });
    }

    /**
     * Renderiza a evolução histórica e a projeção das taxas de remoção da ETE frente à meta de DBO.
     */
    function renderizarGraficoEficiencia(dados) {
        const canvas = document.getElementById('grafico-tendencia-eficiencia');
        if (!canvas || !dados.eficiencias_ete || !dados.eficiencias_ete.rotulos_todos) return;

        const ef = dados.eficiencias_ete;
        const labels = ef.rotulos_todos;
        const cores = {
            'DBO5,20': '#971E84',
            'DQO': '#0284c7',
            'Sólidos Suspensos Totais': '#059669',
        };
        const datasets = [];

        Object.keys(ef.series || {}).forEach(function (nome) {
            const item = ef.series[nome];
            const cor = cores[nome] || '#475569';
            const hist = item.valores_historico || [];
            const prev = (item.regressao && item.regressao.previsoes) || [];
            const { arrHist, arrPrev } = serieConectada(hist, prev);

            datasets.push({
                label: `${nome} (Real)`,
                data: arrHist,
                borderColor: cor,
                backgroundColor: cor,
                borderWidth: 2.2,
                pointRadius: 3.5,
                tension: 0.2,
            });
            datasets.push({
                label: `${nome} (Prev.)`,
                data: arrPrev,
                borderColor: cor,
                borderDash: [5, 5],
                borderWidth: 2,
                pointRadius: 3,
                tension: 0.2,
            });
        });

        datasets.push({
            label: `Meta Legal DBO (>= ${ef.meta_dbo || 60}%)`,
            data: linhaConstante(labels.length, ef.meta_dbo || 60),
            borderColor: '#dc2626',
            borderDash: [4, 4],
            borderWidth: 1.6,
            pointRadius: 0,
        });

        if (chartEf) chartEf.destroy();
        chartEf = new Chart(canvas, {
            type: 'line',
            data: { labels, datasets },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                interaction: { mode: 'index', intersect: false },
                plugins: {
                    legend: {
                        position: 'bottom',
                        labels: {
                            boxWidth: 10,
                            font: { size: 10 },
                            filter: (item) => !item.text.includes('(Prev.)'),
                        },
                    },
                },
                scales: {
                    y: { min: 0, max: 100, grid: { color: 'rgba(148, 163, 184, 0.16)' } },
                    x: { grid: { display: false } },
                },
            },
        });
    }

    /**
     * Renderiza o comparativo P3 vs P4 e a projeção futura de Jusante frente à CONAMA 357 Classe 2.
     */
    function renderizarGraficoRio(dados) {
        const canvas = document.getElementById('grafico-tendencia-rio');
        if (!canvas || !dados.serie_rio || !dados.serie_rio.rotulos_todos) return;

        const r = dados.serie_rio;
        const labels = r.rotulos_todos;
        const histP4 = r.valores_p4_historico || [];
        const prevP4 = (r.regressao_p4 && r.regressao_p4.previsoes) || [];
        const { arrHist, arrPrev } = serieConectada(histP4, prevP4);
        const histP3 = (r.valores_p3_historico || []).concat(new Array(prevP4.length).fill(null));

        const datasets = [
            {
                label: `Montante P3 (${r.unidade})`,
                data: histP3,
                borderColor: '#0284c7',
                backgroundColor: '#0284c7',
                borderWidth: 2,
                pointRadius: 3,
                tension: 0.2,
            },
            {
                label: `Jusante P4 Real (${r.unidade})`,
                data: arrHist,
                borderColor: '#971E84',
                backgroundColor: '#971E84',
                borderWidth: 2.5,
                pointRadius: 4,
                tension: 0.2,
            },
            {
                label: `Previsão P4 (${r.unidade})`,
                data: arrPrev,
                borderColor: '#d97706',
                borderDash: [6, 5],
                borderWidth: 2.5,
                pointRadius: 4,
                pointStyle: 'rectRot',
                tension: 0.2,
            },
        ];

        if (r.limite_max_classe2 !== null && r.limite_max_classe2 !== undefined) {
            datasets.push({
                label: `Limite Máx. Classe 2 (${r.limite_max_classe2})`,
                data: linhaConstante(labels.length, r.limite_max_classe2),
                borderColor: '#dc2626',
                borderDash: [4, 4],
                borderWidth: 1.8,
                pointRadius: 0,
            });
        }
        if (r.limite_min_classe2 !== null && r.limite_min_classe2 !== undefined) {
            datasets.push({
                label: `Limite Mín. Classe 2 (${r.limite_min_classe2})`,
                data: linhaConstante(labels.length, r.limite_min_classe2),
                borderColor: '#059669',
                borderDash: [4, 4],
                borderWidth: 1.8,
                pointRadius: 0,
            });
        }

        if (chartRio) chartRio.destroy();
        chartRio = new Chart(canvas, {
            type: 'line',
            data: { labels, datasets },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                interaction: { mode: 'index', intersect: false },
                plugins: {
                    legend: { position: 'bottom', labels: { boxWidth: 11, font: { size: 10.5 } } },
                },
                scales: {
                    y: { beginAtZero: true, grid: { color: 'rgba(148, 163, 184, 0.16)' } },
                    x: { grid: { display: false } },
                },
            },
        });
    }

    /**
     * Atualiza cartões de KPI, tabelas de projeção e Radar de Risco Preditivo
     * usando criação segura de nós DOM (textContent) e preservando o filtro de busca ativo.
     */
    function atualizarTextosETabelas(dados) {
        const k = dados.kpis || {};
        const elCamp = document.getElementById('kpi-tend-campanhas');
        const elHor = document.getElementById('kpi-tend-horizonte');
        if (elCamp && k.total_campanhas !== undefined) {
            elCamp.textContent = String(k.total_campanhas);
        }
        if (elHor) {
            elHor.textContent = `campanhas | projeção +${dados.horizonte} ${dados.horizonte === 1 ? 'mês' : 'meses'}`;
        }

        const elRiscos = document.getElementById('kpi-tend-riscos');
        const elRiscosSub = document.getElementById('kpi-tend-riscos-sub');
        const criticos = Number(k.riscos_criticos ?? 0);
        const atencao = Number(k.riscos_atencao ?? 0);
        if (elRiscos) {
            elRiscos.textContent = String(criticos);
            const corRisco = criticos > 0 ? 'text-rose-600' : (atencao > 0 ? 'text-amber-600' : 'text-emerald-600');
            elRiscos.className = `telemetry-value ${corRisco}`;
        }
        if (elRiscosSub) {
            elRiscosSub.textContent = `crítico(s) | ${atencao} em atenção`;
        }

        const elDbo = document.getElementById('kpi-tend-dbo');
        const elDboSub = document.getElementById('kpi-tend-dbo-sub');
        const metaDbo = Number((dados.eficiencias_ete && dados.eficiencias_ete.meta_dbo) || 60);
        if (elDbo) {
            const efVal = k.eficiencia_dbo_prevista;
            const temEf = efVal !== null && efVal !== undefined && Number.isFinite(Number(efVal));
            elDbo.textContent = temEf ? `${Number(efVal).toFixed(1)}%` : '--';
            const corDbo = temEf && Number(efVal) < metaDbo ? 'text-rose-600' : 'text-[#971E84]';
            elDbo.className = `telemetry-value ${corDbo}`;
        }
        if (elDboSub) {
            elDboSub.textContent = `em ${k.proximo_mes_label || '--'} (meta >= ${metaDbo}%)`;
        }

        const elDir = document.getElementById('kpi-tend-direcao');
        const elSlope = document.getElementById('kpi-tend-slope');
        if (elDir) elDir.textContent = k.parametro_p2_direcao || '--';
        if (elSlope) {
            if (k.parametro_p2_slope !== null && k.parametro_p2_slope !== undefined) {
                const r2Txt = k.parametro_p2_r2 !== null && k.parametro_p2_r2 !== undefined ? Number(k.parametro_p2_r2).toFixed(2) : '--';
                elSlope.textContent = `${formatarSlope(k.parametro_p2_slope)} ${k.parametro_p2_unidade || ''}/mês | R² ${r2Txt}`;
            } else {
                elSlope.textContent = 'aguardando 2+ campanhas';
            }
        }

        const s = dados.serie_p2 || {};
        const elTitP2 = document.getElementById('titulo-grafico-p2');
        const elBadgeP2 = document.getElementById('badge-risco-p2');
        const elTxtP2 = document.getElementById('texto-risco-p2');
        const elObsP2 = document.getElementById('obs-amostra-p2');
        const tbodyP2 = document.getElementById('tbody-previsao-p2');

        if (elTitP2 && s.parametro) elTitP2.textContent = `Tendência e Previsão: ${s.parametro} (${s.unidade || ''})`;
        if (elBadgeP2 && s.risco) {
            elBadgeP2.className = `stamp-badge ${s.risco.badge_classe || 'stamp-info'}`;
            elBadgeP2.textContent = s.risco.nivel_risco || '--';
        }
        if (elTxtP2 && s.risco) elTxtP2.textContent = s.risco.mensagem || '';
        if (elObsP2 && s.regressao) elObsP2.textContent = s.regressao.observacao_amostra || '';

        if (tbodyP2 && Array.isArray(s.tabela_previsao)) {
            tbodyP2.replaceChildren();
            s.tabela_previsao.forEach(function (row) {
                const tr = document.createElement('tr');
                const tdMes = document.createElement('td');
                tdMes.className = 'font-mono font-semibold text-slate-800';
                tdMes.textContent = row.mes;

                const tdPrev = document.createElement('td');
                tdPrev.className = 'font-mono font-bold text-[#971E84]';
                tdPrev.textContent = row.previsto !== null && row.previsto !== undefined ? `${row.previsto} ${s.unidade || ''}` : '--';

                const tdFaixa = document.createElement('td');
                tdFaixa.className = 'font-mono text-[11px] text-slate-500';
                tdFaixa.textContent = (row.inferior !== null && row.superior !== null) ? `${row.inferior} a ${row.superior}` : '--';

                tr.appendChild(tdMes);
                tr.appendChild(tdPrev);
                tr.appendChild(tdFaixa);
                tbodyP2.appendChild(tr);
            });
        }

        const r = dados.serie_rio || {};
        const elTitRio = document.getElementById('titulo-grafico-rio');
        const elBadgeRio = document.getElementById('badge-risco-rio');
        const elTxtRio = document.getElementById('texto-risco-rio');
        if (elTitRio && r.parametro) elTitRio.textContent = `Tendência em Jusante: ${r.parametro} (${r.unidade || ''})`;
        if (elBadgeRio && r.risco) {
            elBadgeRio.className = `stamp-badge ${r.risco.badge_classe || 'stamp-info'}`;
            elBadgeRio.textContent = r.risco.nivel_risco || '--';
        }
        if (elTxtRio && r.risco) elTxtRio.textContent = r.risco.mensagem || '';

        const tbodyRadar = document.getElementById('tbody-radar-riscos');
        const inputFiltroRadar = document.querySelector('[data-table-filter="tabela-radar-riscos"]');
        const termoFiltro = inputFiltroRadar ? inputFiltroRadar.value.trim().toLowerCase() : '';

        if (tbodyRadar && Array.isArray(dados.radar_riscos)) {
            tbodyRadar.replaceChildren();
            if (dados.radar_riscos.length === 0) {
                const tr = document.createElement('tr');
                const td = document.createElement('td');
                td.colSpan = 8;
                td.className = 'text-center text-slate-500 py-6 font-mono text-xs';
                td.textContent = 'Importe ao menos 2 campanhas mensais para gerar o Radar de Risco Preditivo.';
                tr.appendChild(td);
                tbodyRadar.appendChild(tr);
            } else {
                dados.radar_riscos.forEach(function (item) {
                    const tr = document.createElement('tr');
                    tr.setAttribute('data-searchable', 'true');

                    const valores = [
                        { txt: item.escopo, cls: 'text-slate-500 font-mono text-[11px]' },
                        { txt: item.parametro, cls: 'font-semibold text-slate-900' },
                        { txt: `${item.ultimo_valor} ${item.unidade}`, cls: 'font-mono text-slate-700' },
                        { txt: `${item.proximo_previsto} ${item.unidade}`, cls: 'font-mono font-bold text-[#971E84]' },
                        { txt: `${item.direcao} (${formatarSlope(item.slope)})`, cls: 'font-mono text-slate-700' },
                        { txt: Number(item.r2).toFixed(2), cls: 'font-mono text-slate-500' },
                        { txt: item.limite_texto, cls: 'font-mono text-slate-600' },
                    ];
                    valores.forEach(function (v) {
                        const td = document.createElement('td');
                        td.className = v.cls;
                        td.textContent = v.txt;
                        tr.appendChild(td);
                    });

                    const tdRisco = document.createElement('td');
                    const badge = document.createElement('span');
                    badge.className = `stamp-badge ${item.badge_classe || 'stamp-info'}`;
                    badge.textContent = item.mes_risco ? `${item.nivel_risco} (${item.mes_risco})` : item.nivel_risco;
                    tdRisco.appendChild(badge);
                    tr.appendChild(tdRisco);

                    if (termoFiltro && !(tr.textContent || '').toLowerCase().includes(termoFiltro)) {
                        tr.style.display = 'none';
                    }
                    tbodyRadar.appendChild(tr);
                });
            }
        }
    }

    function renderizarTudo(dados) {
        atualizarTextosETabelas(dados);
        renderizarGraficoP2(dados);
        renderizarGraficoEficiencia(dados);
        renderizarGraficoRio(dados);
    }

    /**
     * Consulta /api/tendencias com os filtros selecionados cancelando requisições
     * anteriores em voo para evitar condições de corrida em trocas rápidas.
     */
    async function recarregarViaApi() {
        const params = new URLSearchParams();
        if (selP2 && selP2.value) params.set('parametro', selP2.value);
        if (selRio && selRio.value) params.set('parametro_rio', selRio.value);
        if (selHorizonte && selHorizonte.value) params.set('horizonte', selHorizonte.value);

        if (tendenciasAbortCtrl) {
            tendenciasAbortCtrl.abort();
        }
        tendenciasAbortCtrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
        const seqAtual = ++tendenciasReqSeq;
        const inicio = Date.now();

        if (erroBanner) erroBanner.classList.add('hidden');
        if (window.EteLoader) window.EteLoader.show();
        try {
            const resp = await fetch(`${apiUrl}?${params.toString()}`, {
                headers: { 'Accept': 'application/json' },
                signal: tendenciasAbortCtrl ? tendenciasAbortCtrl.signal : undefined,
            });
            if (!resp.ok) throw new Error('HTTP ' + resp.status);
            const novosDados = await resp.json();
            if (seqAtual !== tendenciasReqSeq) return;
            if (!novosDados.possui_dados) {
                window.location.reload();
                return;
            }
            dadosAtuais = novosDados;
            renderizarTudo(dadosAtuais);
        } catch (err) {
            if (err && err.name === 'AbortError') return;
            if (seqAtual !== tendenciasReqSeq) return;
            if (erroTexto) erroTexto.textContent = 'Não foi possível atualizar as tendências e previsões.';
            if (erroBanner) erroBanner.classList.remove('hidden');
        } finally {
            if (seqAtual === tendenciasReqSeq && window.EteLoader) {
                const restante = Math.max(0, 180 - (Date.now() - inicio));
                setTimeout(function () {
                    if (seqAtual === tendenciasReqSeq) window.EteLoader.hide(true);
                }, restante);
            }
        }
    }

    if (selP2) selP2.addEventListener('change', recarregarViaApi);
    if (selRio) selRio.addEventListener('change', recarregarViaApi);
    if (selHorizonte) selHorizonte.addEventListener('change', recarregarViaApi);

    renderizarTudo(dadosAtuais);
});
