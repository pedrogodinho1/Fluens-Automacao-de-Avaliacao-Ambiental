(function () {
    const root = document.getElementById('admin-logs-app');
    if (!root) return;

    const LOGS_POR_PAGINA = 20;

    let logsAtuais = [];
    let paginacaoAtual = { pagina: 1, por_pagina: LOGS_POR_PAGINA, total: 0, total_paginas: 1 };
    let kpisAtuais = { total: 0, auth: 0, operacao: 0, admin: 0, seguranca: 0 };

    try {
        logsAtuais = JSON.parse(root.dataset.logs || '[]');
        paginacaoAtual = JSON.parse(root.dataset.paginacao || '{}');
        kpisAtuais = JSON.parse(root.dataset.kpis || '{}');
    } catch (_) {
        logsAtuais = [];
    }

    const tbody = document.getElementById('tabela-logs-tbody');
    const estadoVazio = document.getElementById('logs-estado-vazio');
    const paginacaoBar = document.getElementById('logs-paginacao-bar');
    const paginacaoResumo = document.getElementById('logs-paginacao-resumo');
    const paginacaoControles = document.getElementById('logs-paginacao-controles');
    const contadorVisiveis = document.getElementById('contador-logs-visiveis');

    const inputBusca = document.getElementById('busca-logs');
    const selectCategoria = document.getElementById('filtro-categoria-logs');
    const selectUsuario = document.getElementById('filtro-usuario-logs');
    const btnAtualizar = document.getElementById('btn-atualizar-logs');
    const iconeAtualizar = document.getElementById('icone-atualizar-logs');
    const btnLimparFiltros = document.getElementById('btn-limpar-filtros-logs');

    const kpiTotal = document.getElementById('kpi-logs-total');
    const kpiOperacao = document.getElementById('kpi-logs-operacao');
    const kpiAuth = document.getElementById('kpi-logs-auth');
    const kpiSeguranca = document.getElementById('kpi-logs-seguranca');

    const erroBanner = document.getElementById('logs-erro-banner');
    const erroTexto = document.getElementById('logs-erro-texto');
    const erroFechar = document.getElementById('logs-erro-fechar');

    let debounceTimer = null;
    let controllerAtivo = null;

    const SVG_USUARIO =
        '<svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="lucide lucide-circle-user-round preview-icon">' +
        '<path d="M17.925 20.056a6 6 0 0 0-11.851.001"/>' +
        '<circle cx="12" cy="11" r="4"/>' +
        '<circle cx="12" cy="12" r="10"/>' +
        '</svg>';

    const SVG_CHEVRON_ESQ =
        '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
        '<path d="m15 18-6-6 6-6"/>' +
        '</svg>';

    const SVG_CHEVRON_DIR =
        '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
        '<path d="m9 18 6-6-6-6"/>' +
        '</svg>';

    function escaparHtml(valor) {
        return String(valor || '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function formatarDataHoraLocal(iso) {
        if (!iso) return '—';
        const data = new Date(iso);
        if (Number.isNaN(data.getTime())) {
            return String(iso).replace('T', ' ').slice(0, 19);
        }
        return data.toLocaleString('pt-BR', {
            day: '2-digit',
            month: '2-digit',
            year: 'numeric',
            hour: '2-digit',
            minute: '2-digit',
            second: '2-digit',
        });
    }

    function classeBadgeCategoria(categoria) {
        if (categoria === 'seguranca') return 'stamp-badge stamp-violacao';
        if (categoria === 'admin') return 'stamp-badge stamp-atencao';
        if (categoria === 'operacao') return 'stamp-badge bg-slate-100 text-slate-700 border border-slate-300';
        return 'stamp-badge stamp-info';
    }

    function gerarIndicesPaginas(atual, total) {
        if (total <= 7) {
            return Array.from({ length: total }, (_, i) => i + 1);
        }
        const indices = [1];
        const inicio = Math.max(2, atual - 1);
        const fim = Math.min(total - 1, atual + 1);
        if (inicio > 2) indices.push('...');
        for (let p = inicio; p <= fim; p += 1) {
            indices.push(p);
        }
        if (fim < total - 1) indices.push('...');
        indices.push(total);
        return indices;
    }

    function atualizarKpis(kpis) {
        if (!kpis) return;
        if (kpiTotal) kpiTotal.textContent = String(kpis.total || 0);
        if (kpiOperacao) kpiOperacao.textContent = String(kpis.operacao || 0);
        if (kpiAuth) kpiAuth.textContent = String(kpis.auth || 0);
        if (kpiSeguranca) {
            const seg = Number(kpis.seguranca || 0);
            kpiSeguranca.textContent = String(seg);
            kpiSeguranca.className = seg > 0
                ? 'telemetry-value text-rose-700'
                : 'telemetry-value text-slate-600';
        }
    }

    function renderizarPaginacao(paginacao, quantidadePagina) {
        if (!paginacaoBar || !paginacaoResumo || !paginacaoControles) return;
        const total = Number(paginacao.total || 0);
        const pagina = Number(paginacao.pagina || 1);
        const porPagina = Number(paginacao.por_pagina || LOGS_POR_PAGINA);
        const totalPaginas = Math.max(1, Number(paginacao.total_paginas || 1));

        if (!total) {
            paginacaoBar.classList.add('hidden');
            paginacaoControles.innerHTML = '';
            return;
        }
        paginacaoBar.classList.remove('hidden');

        const inicio = (pagina - 1) * porPagina + 1;
        const fim = Math.min(inicio + quantidadePagina - 1, total);
        const rotulo = total === 1 ? 'registro' : 'registros';
        paginacaoResumo.textContent =
            `Exibindo ${inicio}–${fim} de ${total} ${rotulo} • Página ${pagina} de ${totalPaginas}`;

        const indices = gerarIndicesPaginas(pagina, totalPaginas);
        const botoes = [];

        botoes.push(
            `<button type="button" data-page-target="${pagina - 1}" aria-label="Página anterior" title="Página anterior" ${pagina <= 1 ? 'disabled' : ''} class="pagination-btn">${SVG_CHEVRON_ESQ}</button>`
        );

        indices.forEach((item) => {
            if (item === '...') {
                botoes.push('<span class="px-1.5 text-xs font-mono text-slate-400 select-none">…</span>');
                return;
            }
            const ativa = item === pagina;
            botoes.push(
                `<button type="button" data-page-target="${item}" aria-label="Ir para página ${item}" ${ativa ? 'aria-current="page"' : ''} class="pagination-btn ${ativa ? 'active' : ''}">${item}</button>`
            );
        });

        botoes.push(
            `<button type="button" data-page-target="${pagina + 1}" aria-label="Próxima página" title="Próxima página" ${pagina >= totalPaginas ? 'disabled' : ''} class="pagination-btn">${SVG_CHEVRON_DIR}</button>`
        );

        paginacaoControles.innerHTML = botoes.join('');
    }

    function renderizarTabela() {
        atualizarKpis(kpisAtuais);
        const total = Number(paginacaoAtual.total || 0);
        if (contadorVisiveis) {
            contadorVisiveis.textContent = `${total} ${total === 1 ? 'registro' : 'registros'}`;
        }

        if (!logsAtuais.length) {
            tbody.innerHTML = '';
            if (estadoVazio) estadoVazio.classList.remove('hidden');
            renderizarPaginacao(paginacaoAtual, 0);
            return;
        }
        if (estadoVazio) estadoVazio.classList.add('hidden');

        tbody.innerHTML = logsAtuais.map((log) => {
            const dataFmt = escaparHtml(formatarDataHoraLocal(log.criado_em));
            const nomeEsc = escaparHtml(log.usuario_nome || 'Anônimo');
            const emailEsc = escaparHtml(log.usuario_email || 'anonimo');
            const acaoEsc = escaparHtml(log.acao_rotulo || log.acao || 'Evento');
            const detalhesEsc = escaparHtml(log.detalhes || '');
            const catRotuloEsc = escaparHtml(log.categoria_rotulo || log.categoria || '');
            const catClasse = classeBadgeCategoria(log.categoria);
            const rotaEsc = escaparHtml(log.rota || '/');
            const ipEsc = escaparHtml(log.ip || '');

            return (
                `<tr data-log-row-id="${Number(log.id)}">` +
                    `<td class="font-mono text-slate-600 whitespace-nowrap tabular-nums">${dataFmt}</td>` +
                    '<td>' +
                        '<div class="flex items-center gap-2.5 min-w-0">' +
                            `<span class="text-slate-500 flex items-center justify-center shrink-0" aria-hidden="true">${SVG_USUARIO}</span>` +
                            '<div class="min-w-0">' +
                                `<p class="font-semibold text-slate-900 truncate">${nomeEsc}</p>` +
                                `<p class="text-[11px] font-mono text-slate-500 truncate">${emailEsc}</p>` +
                            '</div>' +
                        '</div>' +
                    '</td>' +
                    '<td>' +
                        '<div class="min-w-0 max-w-md">' +
                            `<p class="font-semibold text-slate-900">${acaoEsc}</p>` +
                            (detalhesEsc ? `<p class="text-[11px] text-slate-500 mt-0.5 leading-snug">${detalhesEsc}</p>` : '') +
                        '</div>' +
                    '</td>' +
                    `<td class="whitespace-nowrap"><span class="${catClasse}">${catRotuloEsc}</span></td>` +
                    '<td class="font-mono text-[11px] text-slate-500 whitespace-nowrap">' +
                        `<div>${rotaEsc}</div>` +
                        (ipEsc ? `<div class="text-[10px] text-slate-400">${ipEsc}</div>` : '') +
                    '</td>' +
                '</tr>'
            );
        }).join('');

        renderizarPaginacao(paginacaoAtual, logsAtuais.length);
    }

    function exibirErro(mensagem) {
        if (!erroBanner || !erroTexto) return;
        erroTexto.textContent = mensagem || 'Não foi possível carregar os registros de log.';
        erroBanner.classList.remove('hidden');
    }

    function ocultarErro() {
        if (erroBanner) erroBanner.classList.add('hidden');
    }

    if (erroFechar) {
        erroFechar.addEventListener('click', ocultarErro);
    }

    async function carregarLogs(paginaDestino, rolarParaTopo) {
        if (controllerAtivo) {
            controllerAtivo.abort();
        }
        controllerAtivo = new AbortController();

        const params = new URLSearchParams();
        const busca = inputBusca ? inputBusca.value.trim() : '';
        const categoria = selectCategoria ? selectCategoria.value : '';
        const usuarioId = selectUsuario ? selectUsuario.value : '';

        if (busca) params.set('busca', busca);
        if (categoria) params.set('categoria', categoria);
        if (usuarioId) params.set('usuario_id', usuarioId);
        params.set('pagina', String(paginaDestino || 1));
        params.set('por_pagina', String(LOGS_POR_PAGINA));

        if (btnAtualizar) btnAtualizar.disabled = true;
        if (iconeAtualizar) iconeAtualizar.classList.add('animate-spin');
        ocultarErro();

        try {
            const resp = await fetch(`/api/admin/logs?${params.toString()}`, {
                headers: { 'Accept': 'application/json' },
                signal: controllerAtivo.signal,
            });
            if (!resp.ok) {
                throw new Error('Não foi possível atualizar os logs agora.');
            }
            const dados = await resp.json();
            logsAtuais = Array.isArray(dados.logs) ? dados.logs : [];
            paginacaoAtual = dados.paginacao || paginacaoAtual;
            kpisAtuais = dados.kpis || kpisAtuais;
            renderizarTabela();

            if (rolarParaTopo) {
                const cardTabela = tbody.closest('.station-card');
                if (cardTabela && cardTabela.getBoundingClientRect().top < 0) {
                    cardTabela.scrollIntoView({ behavior: 'smooth', block: 'start' });
                }
            }
        } catch (err) {
            if (err && err.name === 'AbortError') return;
            exibirErro(err.message);
        } finally {
            if (btnAtualizar) btnAtualizar.disabled = false;
            if (iconeAtualizar) iconeAtualizar.classList.remove('animate-spin');
        }
    }

    if (inputBusca) {
        inputBusca.addEventListener('input', () => {
            clearTimeout(debounceTimer);
            debounceTimer = window.setTimeout(() => carregarLogs(1, false), 250);
        });
    }

    if (selectCategoria) {
        selectCategoria.addEventListener('change', () => carregarLogs(1, false));
    }

    if (selectUsuario) {
        selectUsuario.addEventListener('change', () => carregarLogs(1, false));
    }

    if (btnAtualizar) {
        btnAtualizar.addEventListener('click', () => {
            carregarLogs(Number(paginacaoAtual.pagina || 1), false);
        });
    }

    if (paginacaoControles) {
        paginacaoControles.addEventListener('click', (event) => {
            const btn = event.target.closest('button[data-page-target]');
            if (!btn || btn.disabled) return;
            const destino = Number(btn.dataset.pageTarget);
            if (!Number.isFinite(destino) || destino < 1 || destino === Number(paginacaoAtual.pagina || 1)) return;
            carregarLogs(destino, true);
        });
    }

    if (btnLimparFiltros) {
        btnLimparFiltros.addEventListener('click', () => {
            if (inputBusca) {
                inputBusca.value = '';
                inputBusca.dispatchEvent(new Event('change'));
            }
            if (selectCategoria) selectCategoria.value = '';
            if (selectUsuario) selectUsuario.value = '';
            carregarLogs(1, false);
        });
    }

    renderizarTabela();
})();
