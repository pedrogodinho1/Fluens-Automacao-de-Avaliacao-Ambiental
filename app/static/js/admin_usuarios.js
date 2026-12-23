(function () {
    const root = document.getElementById('admin-usuarios-app');
    if (!root) return;

    let csrfToken = root.dataset.csrf || '';
    const currentUserId = Number(root.dataset.currentUserId || 0);
    let usuarios = [];
    let permissoesDisponiveis = [];

    try {
        usuarios = JSON.parse(root.dataset.usuarios || '[]');
        permissoesDisponiveis = JSON.parse(root.dataset.permissoes || '[]');
    } catch (_) {
        usuarios = [];
        permissoesDisponiveis = [];
    }

    const totalPermissoesSistema = permissoesDisponiveis.length || 6;
    const USUARIOS_POR_PAGINA = 20;

    const tbody = document.getElementById('tabela-usuarios-tbody');
    const estadoVazio = document.getElementById('usuarios-estado-vazio');
    const paginacaoBar = document.getElementById('usuarios-paginacao-bar');
    const paginacaoResumo = document.getElementById('usuarios-paginacao-resumo');
    const paginacaoControles = document.getElementById('usuarios-paginacao-controles');
    const contadorVisiveis = document.getElementById('contador-usuarios-visiveis');
    const inputBusca = document.getElementById('busca-usuarios');
    const selectOrdem = document.getElementById('filtro-ordem-usuarios');
    const selectPapel = document.getElementById('filtro-papel-usuarios');
    const selectStatus = document.getElementById('filtro-status-usuarios');
    const alphaButtons = Array.from(document.querySelectorAll('[data-alpha-letter]'));
    const btnLimparFiltros = document.getElementById('btn-limpar-filtros-usuarios');

    const kpiTotal = document.getElementById('kpi-usuarios-total');
    const kpiAtivos = document.getElementById('kpi-usuarios-ativos');
    const kpiInativos = document.getElementById('kpi-usuarios-inativos');
    const kpiAdmins = document.getElementById('kpi-usuarios-admins');

    const banner = document.getElementById('admin-feedback-banner');
    const bannerTag = document.getElementById('admin-feedback-tag');
    const bannerTexto = document.getElementById('admin-feedback-texto');
    const bannerFechar = document.getElementById('admin-feedback-fechar');
    let bannerTimer = null;

    let letraAtiva = '';
    let paginaAtual = 1;

    const SVG_CHEVRON_ESQ =
        '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
        '<path d="m15 18-6-6 6-6"/>' +
        '</svg>';

    const SVG_CHEVRON_DIR =
        '<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
        '<path d="m9 18 6-6-6-6"/>' +
        '</svg>';

    const SVG_USUARIO =
        '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="lucide lucide-circle-user-round preview-icon">' +
        '<path d="M17.925 20.056a6 6 0 0 0-11.851.001"/>' +
        '<circle cx="12" cy="11" r="4"/>' +
        '<circle cx="12" cy="12" r="10"/>' +
        '</svg>';

    const SVG_OLHO =
        '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="lucide lucide-eye preview-icon">' +
        '<path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0"/>' +
        '<circle cx="12" cy="12" r="3"/>' +
        '</svg>';

    const SVG_CHAVE =
        '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="lucide lucide-key-round preview-icon">' +
        '<path d="M2.586 17.414A2 2 0 0 0 2 18.828V21a1 1 0 0 0 1 1h3a1 1 0 0 0 1-1v-1a1 1 0 0 1 1-1h1a1 1 0 0 0 1-1v-1a1 1 0 0 1 1-1h.172a2 2 0 0 0 1.414-.586l.814-.814a6.5 6.5 0 1 0-4-4z"/>' +
        '<circle cx="16.5" cy="7.5" r=".5" fill="currentColor"/>' +
        '</svg>';

    const SVG_LIXEIRA =
        '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="lucide lucide-trash preview-icon">' +
        '<path d="M10 11v6"/>' +
        '<path d="M14 11v6"/>' +
        '<path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/>' +
        '<path d="M3 6h18"/>' +
        '<path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>' +
        '</svg>';

    function normalizarTexto(valor) {
        return String(valor || '')
            .normalize('NFD')
            .replace(/[\u0300-\u036f]/g, '')
            .toLowerCase()
            .trim();
    }

    function escaparHtml(valor) {
        return String(valor || '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function formatarDataIso(iso) {
        if (!iso) return 'Nunca acessou';
        const limpo = String(iso).replace('T', ' ').slice(0, 16);
        const partes = limpo.match(/^(\d{4})-(\d{2})-(\d{2})\s(\d{2}:\d{2})$/);
        if (!partes) return limpo;
        return `${partes[3]}/${partes[2]}/${partes[1]} ${partes[4]}`;
    }

    function inicialNome(nome) {
        const limpo = normalizarTexto(nome);
        return limpo ? limpo.charAt(0).toUpperCase() : '';
    }

    function encontrarUsuario(id) {
        return usuarios.find((u) => Number(u.id) === Number(id)) || null;
    }

    function exibirFeedback(tipo, mensagem) {
        if (!banner) return;
        clearTimeout(bannerTimer);
        const erro = tipo === 'error';
        banner.className = erro
            ? 'p-3.5 rounded-lg border text-xs font-medium flex items-center justify-between gap-3 bg-rose-50 border-rose-200 text-rose-800'
            : 'p-3.5 rounded-lg border text-xs font-medium flex items-center justify-between gap-3 bg-emerald-50 border-emerald-200 text-emerald-800';
        bannerTag.textContent = erro ? '[ERRO]' : '[SUCESSO]';
        bannerTexto.textContent = mensagem;
        banner.classList.remove('hidden');
        bannerTimer = window.setTimeout(() => {
            banner.classList.add('hidden');
        }, 10000);
    }

    if (bannerFechar) {
        bannerFechar.addEventListener('click', () => {
            clearTimeout(bannerTimer);
            banner.classList.add('hidden');
        });
    }

    function exibirErroModal(el, mensagem) {
        if (!el) return;
        if (!mensagem) {
            el.textContent = '';
            el.classList.add('hidden');
            return;
        }
        el.textContent = mensagem;
        el.classList.remove('hidden');
    }

    async function postJson(url, payload) {
        const resp = await fetch(url, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Accept': 'application/json',
                'X-CSRF-Token': csrfToken,
            },
            body: JSON.stringify(payload || {}),
        });
        let dados = {};
        try {
            dados = await resp.json();
        } catch (_) {
            dados = {};
        }
        if (dados.csrf_token) {
            csrfToken = dados.csrf_token;
        }
        if (!resp.ok) {
            throw new Error(dados.erro || 'Não foi possível concluir a operação.');
        }
        return dados;
    }

    function atualizarKpis() {
        const total = usuarios.length;
        const ativos = usuarios.filter((u) => Boolean(u.ativo)).length;
        const inativos = total - ativos;
        const admins = usuarios.filter((u) => Boolean(u.eh_admin)).length;

        if (kpiTotal) kpiTotal.textContent = String(total);
        if (kpiAtivos) kpiAtivos.textContent = String(ativos);
        if (kpiInativos) kpiInativos.textContent = String(inativos);
        if (kpiAdmins) kpiAdmins.textContent = String(admins);
    }

    function atualizarBotoesAlfabeticos() {
        const letrasPresentes = new Set(usuarios.map((u) => inicialNome(u.nome)));
        if (letraAtiva && !letrasPresentes.has(letraAtiva)) {
            letraAtiva = '';
        }
        alphaButtons.forEach((btn) => {
            const letra = btn.dataset.alphaLetter || '';
            const ativo = letra === letraAtiva;
            btn.classList.toggle('active', ativo);
            btn.setAttribute('aria-pressed', ativo ? 'true' : 'false');
            if (letra) {
                btn.disabled = !letrasPresentes.has(letra);
            }
        });
    }

    function obterUsuariosFiltradosEOrdenados() {
        const termo = normalizarTexto(inputBusca ? inputBusca.value : '');
        const papel = selectPapel ? selectPapel.value : '';
        const status = selectStatus ? selectStatus.value : '';
        const ordem = selectOrdem ? selectOrdem.value : 'nome_asc';

        const filtrados = usuarios.filter((u) => {
            if (papel && u.papel !== papel) return false;
            if (status === 'ativo' && !u.ativo) return false;
            if (status === 'inativo' && u.ativo) return false;
            if (letraAtiva && inicialNome(u.nome) !== letraAtiva) return false;
            if (termo) {
                const alvo = normalizarTexto(`${u.nome} ${u.email}`);
                if (!alvo.includes(termo)) return false;
            }
            return true;
        });

        filtrados.sort((a, b) => {
            if (ordem === 'nome_desc') {
                return b.nome.localeCompare(a.nome, 'pt-BR', { sensitivity: 'base' });
            }
            if (ordem === 'email_asc') {
                return a.email.localeCompare(b.email, 'pt-BR', { sensitivity: 'base' });
            }
            if (ordem === 'email_desc') {
                return b.email.localeCompare(a.email, 'pt-BR', { sensitivity: 'base' });
            }
            return a.nome.localeCompare(b.nome, 'pt-BR', { sensitivity: 'base' });
        });

        return filtrados;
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

    function renderizarPaginacao(totalFiltrado, inicioIdx, fimIdx, totalPaginas) {
        if (!paginacaoBar || !paginacaoResumo || !paginacaoControles) return;
        if (!totalFiltrado) {
            paginacaoBar.classList.add('hidden');
            paginacaoControles.innerHTML = '';
            return;
        }
        paginacaoBar.classList.remove('hidden');

        const rotuloContas = totalFiltrado === 1 ? 'conta' : 'contas';
        paginacaoResumo.textContent =
            `Exibindo ${inicioIdx + 1}–${fimIdx} de ${totalFiltrado} ${rotuloContas} • Página ${paginaAtual} de ${totalPaginas}`;

        const indices = gerarIndicesPaginas(paginaAtual, totalPaginas);
        const botoes = [];

        botoes.push(
            `<button type="button" data-page-target="${paginaAtual - 1}" aria-label="Página anterior" title="Página anterior" ${paginaAtual <= 1 ? 'disabled' : ''} class="pagination-btn">${SVG_CHEVRON_ESQ}</button>`
        );

        indices.forEach((item) => {
            if (item === '...') {
                botoes.push('<span class="px-1.5 text-xs font-mono text-slate-400 select-none">…</span>');
                return;
            }
            const ativa = item === paginaAtual;
            botoes.push(
                `<button type="button" data-page-target="${item}" aria-label="Ir para página ${item}" ${ativa ? 'aria-current="page"' : ''} class="pagination-btn ${ativa ? 'active' : ''}">${item}</button>`
            );
        });

        botoes.push(
            `<button type="button" data-page-target="${paginaAtual + 1}" aria-label="Próxima página" title="Próxima página" ${paginaAtual >= totalPaginas ? 'disabled' : ''} class="pagination-btn">${SVG_CHEVRON_DIR}</button>`
        );

        paginacaoControles.innerHTML = botoes.join('');
    }

    function renderizarTabela() {
        atualizarKpis();
        atualizarBotoesAlfabeticos();

        const lista = obterUsuariosFiltradosEOrdenados();
        const totalFiltrado = lista.length;
        const totalPaginas = Math.max(1, Math.ceil(totalFiltrado / USUARIOS_POR_PAGINA));
        if (paginaAtual > totalPaginas) {
            paginaAtual = totalPaginas;
        }

        if (contadorVisiveis) {
            contadorVisiveis.textContent = `${totalFiltrado} ${totalFiltrado === 1 ? 'conta' : 'contas'}`;
        }

        if (!totalFiltrado) {
            tbody.innerHTML = '';
            if (estadoVazio) estadoVazio.classList.remove('hidden');
            renderizarPaginacao(0, 0, 0, 1);
            return;
        }
        if (estadoVazio) estadoVazio.classList.add('hidden');

        const inicioIdx = (paginaAtual - 1) * USUARIOS_POR_PAGINA;
        const fimIdx = Math.min(inicioIdx + USUARIOS_POR_PAGINA, totalFiltrado);
        const paginaItens = lista.slice(inicioIdx, fimIdx);

        tbody.innerHTML = paginaItens.map((u) => {
            const ehProprio = Number(u.id) === currentUserId;
            const nomeEsc = escaparHtml(u.nome);
            const emailEsc = escaparHtml(u.email);
            const badgeVoce = ehProprio
                ? '<span class="px-1.5 py-0.5 rounded bg-slate-100 border border-slate-200 text-[9px] font-mono font-semibold text-slate-600 uppercase">Você</span>'
                : '';
            const badgePerfil = u.eh_admin
                ? '<span class="stamp-badge bg-slate-100 text-slate-700 border border-slate-300">Admin</span>'
                : '<span class="stamp-badge stamp-info">Usuário</span>';
            const badgeStatus = u.ativo
                ? '<span class="stamp-badge stamp-conforme">Ativo</span>'
                : '<span class="stamp-badge stamp-violacao">Desativado</span>';
            const resumoPermissoes = u.eh_admin
                ? '<span class="text-slate-700 font-medium">Acesso integral</span>'
                : `${Number(u.total_permissoes_ativas || 0)}/${totalPermissoesSistema} páginas`;
            const ultimoAcesso = escaparHtml(formatarDataIso(u.ultimo_login_em));
            const tituloExcluir = ehProprio
                ? 'Você não pode excluir a própria conta'
                : 'Excluir usuário';

            return (
                `<tr data-user-row-id="${Number(u.id)}">` +
                    '<td>' +
                        '<div class="flex items-center gap-2.5 min-w-0">' +
                            `<span class="text-slate-500 flex items-center justify-center shrink-0" aria-hidden="true">${SVG_USUARIO}</span>` +
                            '<div class="min-w-0">' +
                                `<div class="flex items-center gap-1.5"><span class="font-semibold text-slate-900 truncate">${nomeEsc}</span>${badgeVoce}</div>` +
                            '</div>' +
                        '</div>' +
                    '</td>' +
                    `<td class="font-mono text-slate-600">${emailEsc}</td>` +
                    `<td>${badgePerfil}</td>` +
                    `<td>${badgeStatus}</td>` +
                    `<td class="font-mono text-slate-600 tabular-nums">${resumoPermissoes}</td>` +
                    `<td class="font-mono text-slate-500 tabular-nums">${ultimoAcesso}</td>` +
                    '<td>' +
                        '<div class="flex items-center justify-center gap-1.5">' +
                            `<button type="button" data-action="ficha" data-user-id="${Number(u.id)}" title="Ver ficha do usuário" aria-label="Ver ficha de ${nomeEsc}" class="admin-action-btn">${SVG_OLHO}</button>` +
                            `<button type="button" data-action="permissoes" data-user-id="${Number(u.id)}" title="Permissões de páginas" aria-label="Editar permissões de ${nomeEsc}" class="admin-action-btn">${SVG_CHAVE}</button>` +
                            `<button type="button" data-action="excluir" data-user-id="${Number(u.id)}" title="${tituloExcluir}" aria-label="Excluir ${nomeEsc}" ${ehProprio ? 'disabled' : ''} class="admin-action-btn admin-action-btn-danger">${SVG_LIXEIRA}</button>` +
                        '</div>' +
                    '</td>' +
                '</tr>'
            );
        }).join('');

        renderizarPaginacao(totalFiltrado, inicioIdx, fimIdx, totalPaginas);
    }

    function abrirModal(modalId) {
        const modal = document.getElementById(modalId);
        if (!modal) return;
        modal.hidden = false;
        document.body.style.overflow = 'hidden';
        const foco = modal.querySelector('input:not([type="hidden"]):not(:disabled), select:not(:disabled), button[type="submit"]:not(:disabled)');
        if (foco) foco.focus();
    }

    function fecharModal(modalId) {
        const modal = document.getElementById(modalId);
        if (!modal) return;
        modal.hidden = true;
        const algumAberto = Array.from(document.querySelectorAll('.admin-modal-backdrop')).some((el) => !el.hidden);
        if (!algumAberto) {
            document.body.style.overflow = '';
        }
    }

    document.querySelectorAll('[data-close-modal]').forEach((btn) => {
        btn.addEventListener('click', () => fecharModal(btn.dataset.closeModal));
    });

    document.querySelectorAll('.admin-modal-backdrop').forEach((backdrop) => {
        backdrop.addEventListener('click', (event) => {
            if (event.target === backdrop) {
                fecharModal(backdrop.id);
            }
        });
    });

    document.addEventListener('keydown', (event) => {
        if (event.key !== 'Escape') return;
        document.querySelectorAll('.admin-modal-backdrop').forEach((modal) => {
            if (!modal.hidden) fecharModal(modal.id);
        });
    });

    // Alternadores de visibilidade de senha nos modais
    document.querySelectorAll('[data-toggle-pwd]').forEach((btn) => {
        btn.addEventListener('click', () => {
            const input = document.getElementById(btn.dataset.togglePwd);
            if (!input) return;
            const mostrar = input.type === 'password';
            input.type = mostrar ? 'text' : 'password';
            const eyeOpen = btn.querySelector('[data-eye-open]');
            const eyeClosed = btn.querySelector('[data-eye-closed]');
            if (eyeOpen) eyeOpen.classList.toggle('hidden', mostrar);
            if (eyeClosed) eyeClosed.classList.toggle('hidden', !mostrar);
        });
    });

    // Modal 1: Ficha do Usuário
    const formFicha = document.getElementById('form-ficha-usuario');
    const fichaErro = document.getElementById('ficha-erro');
    const fichaId = document.getElementById('ficha-usuario-id');
    const fichaSubtitulo = document.getElementById('ficha-subtitulo-meta');
    const fichaDatas = document.getElementById('ficha-datas-meta');
    const fichaStatusBadge = document.getElementById('ficha-status-badge');
    const fichaNome = document.getElementById('ficha-nome');
    const fichaEmail = document.getElementById('ficha-email');
    const fichaPapel = document.getElementById('ficha-papel');
    const fichaAtivo = document.getElementById('ficha-ativo');
    const fichaAtivoLegenda = document.getElementById('ficha-ativo-legenda');
    const fichaNovaSenha = document.getElementById('ficha-nova-senha');
    const fichaConfirmarSenha = document.getElementById('ficha-confirmar-senha');
    const btnSalvarFicha = document.getElementById('btn-salvar-ficha');

    function atualizarPreviewStatusFicha() {
        const ativo = Boolean(fichaAtivo.checked);
        fichaStatusBadge.textContent = ativo ? 'Ativo' : 'Desativado';
        fichaStatusBadge.className = ativo
            ? 'stamp-badge stamp-conforme shrink-0'
            : 'stamp-badge stamp-violacao shrink-0';
        fichaAtivoLegenda.textContent = ativo ? 'Conta ativa' : 'Conta desativada';
    }

    if (fichaAtivo) {
        fichaAtivo.addEventListener('change', atualizarPreviewStatusFicha);
    }

    function abrirModalFicha(usuario) {
        exibirErroModal(fichaErro, '');
        const ehProprio = Number(usuario.id) === currentUserId;
        fichaId.value = String(usuario.id);
        fichaSubtitulo.textContent = `Conta #${usuario.id}${ehProprio ? ' • sua conta' : ''}`;
        fichaDatas.textContent = `Criada em ${formatarDataIso(usuario.criado_em)} • Último acesso: ${formatarDataIso(usuario.ultimo_login_em)}`;
        fichaNome.value = usuario.nome || '';
        fichaEmail.value = usuario.email || '';
        fichaPapel.value = usuario.papel || 'usuario';
        fichaPapel.disabled = ehProprio;
        fichaAtivo.checked = Boolean(usuario.ativo);
        fichaAtivo.disabled = ehProprio;
        fichaNovaSenha.value = '';
        fichaConfirmarSenha.value = '';
        fichaNovaSenha.type = 'password';
        fichaConfirmarSenha.type = 'password';
        document.querySelectorAll('#modal-ficha-usuario [data-toggle-pwd]').forEach((btn) => {
            const open = btn.querySelector('[data-eye-open]');
            const closed = btn.querySelector('[data-eye-closed]');
            if (open) open.classList.remove('hidden');
            if (closed) closed.classList.add('hidden');
        });
        atualizarPreviewStatusFicha();
        abrirModal('modal-ficha-usuario');
    }

    if (formFicha) {
        formFicha.addEventListener('submit', async (event) => {
            event.preventDefault();
            exibirErroModal(fichaErro, '');
            const id = Number(fichaId.value);
            const atual = encontrarUsuario(id);
            if (!atual) return;

            const novaSenha = fichaNovaSenha.value;
            const confirmarSenha = fichaConfirmarSenha.value;
            if (novaSenha || confirmarSenha) {
                if (novaSenha.length < 8) {
                    exibirErroModal(fichaErro, 'A nova senha deve ter pelo menos 8 caracteres.');
                    return;
                }
                if (novaSenha !== confirmarSenha) {
                    exibirErroModal(fichaErro, 'A confirmação da nova senha não confere.');
                    return;
                }
            }

            btnSalvarFicha.disabled = true;
            btnSalvarFicha.textContent = 'Salvando...';
            try {
                const payloadEditar = {
                    nome: fichaNome.value.trim(),
                    email: fichaEmail.value.trim(),
                };
                if (!fichaPapel.disabled) payloadEditar.papel = fichaPapel.value;
                if (!fichaAtivo.disabled) payloadEditar.ativo = fichaAtivo.checked;

                const respEdit = await postJson(`/api/admin/usuarios/${id}/editar`, payloadEditar);
                let usuarioAtualizado = respEdit.usuario;

                if (novaSenha) {
                    const respSenha = await postJson(`/api/admin/usuarios/${id}/senha`, {
                        nova_senha: novaSenha,
                        confirmar_senha: confirmarSenha,
                    });
                    usuarioAtualizado = respSenha.usuario || usuarioAtualizado;
                }

                const idx = usuarios.findIndex((u) => Number(u.id) === id);
                if (idx >= 0 && usuarioAtualizado) {
                    usuarios[idx] = usuarioAtualizado;
                }
                renderizarTabela();
                fecharModal('modal-ficha-usuario');
                exibirFeedback(
                    'success',
                    novaSenha
                        ? `Ficha e senha de ${usuarioAtualizado.email} atualizadas com sucesso.`
                        : `Ficha de ${usuarioAtualizado.email} atualizada com sucesso.`
                );
            } catch (err) {
                exibirErroModal(fichaErro, err.message);
            } finally {
                btnSalvarFicha.disabled = false;
                btnSalvarFicha.textContent = 'Salvar alterações';
            }
        });
    }

    // Modal 2: Permissões de Páginas
    const formPerm = document.getElementById('form-permissoes-usuario');
    const permErro = document.getElementById('perm-erro');
    const permId = document.getElementById('perm-usuario-id');
    const permNome = document.getElementById('perm-usuario-nome');
    const permEmail = document.getElementById('perm-usuario-email');
    const permAvisoAdmin = document.getElementById('perm-aviso-admin');
    const permAcoesRapidas = document.getElementById('perm-acoes-rapidas');
    const permCheckboxes = Array.from(document.querySelectorAll('[data-perm-checkbox]'));
    const btnSalvarPerm = document.getElementById('btn-salvar-permissoes');
    const btnMarcarTodas = document.getElementById('btn-perm-marcar-todas');
    const btnDesmarcarTodas = document.getElementById('btn-perm-desmarcar-todas');

    function abrirModalPermissoes(usuario) {
        exibirErroModal(permErro, '');
        permId.value = String(usuario.id);
        permNome.textContent = usuario.nome;
        permEmail.textContent = usuario.email;

        const ehAdmin = Boolean(usuario.eh_admin);
        permAvisoAdmin.classList.toggle('hidden', !ehAdmin);
        permAcoesRapidas.classList.toggle('hidden', ehAdmin);
        btnSalvarPerm.disabled = ehAdmin;

        const mapa = usuario.permissoes || {};
        permCheckboxes.forEach((cb) => {
            const chave = cb.dataset.permCheckbox;
            cb.checked = ehAdmin ? true : Boolean(mapa[chave]);
            cb.disabled = ehAdmin;
        });

        abrirModal('modal-permissoes-usuario');
    }

    if (btnMarcarTodas) {
        btnMarcarTodas.addEventListener('click', () => {
            permCheckboxes.forEach((cb) => {
                if (!cb.disabled) cb.checked = true;
            });
        });
    }

    if (btnDesmarcarTodas) {
        btnDesmarcarTodas.addEventListener('click', () => {
            permCheckboxes.forEach((cb) => {
                if (!cb.disabled) cb.checked = false;
            });
        });
    }

    if (formPerm) {
        formPerm.addEventListener('submit', async (event) => {
            event.preventDefault();
            exibirErroModal(permErro, '');
            const id = Number(permId.value);
            const permissoes = {};
            permCheckboxes.forEach((cb) => {
                permissoes[cb.dataset.permCheckbox] = Boolean(cb.checked);
            });

            btnSalvarPerm.disabled = true;
            btnSalvarPerm.textContent = 'Salvando...';
            try {
                const resp = await postJson(`/api/admin/usuarios/${id}/permissoes`, { permissoes });
                const idx = usuarios.findIndex((u) => Number(u.id) === id);
                if (idx >= 0 && resp.usuario) {
                    usuarios[idx] = resp.usuario;
                }
                renderizarTabela();
                fecharModal('modal-permissoes-usuario');
                exibirFeedback('success', resp.mensagem || 'Permissões atualizadas com sucesso.');
            } catch (err) {
                exibirErroModal(permErro, err.message);
            } finally {
                btnSalvarPerm.disabled = false;
                btnSalvarPerm.textContent = 'Salvar permissões';
            }
        });
    }

    // Modal 3: Excluir Usuário
    const formExcluir = document.getElementById('form-excluir-usuario');
    const excluirErro = document.getElementById('excluir-erro');
    const excluirId = document.getElementById('excluir-usuario-id');
    const excluirNome = document.getElementById('excluir-usuario-nome');
    const excluirEmail = document.getElementById('excluir-usuario-email');
    const btnConfirmarExclusao = document.getElementById('btn-confirmar-exclusao');

    function abrirModalExcluir(usuario) {
        exibirErroModal(excluirErro, '');
        excluirId.value = String(usuario.id);
        excluirNome.textContent = usuario.nome;
        excluirEmail.textContent = usuario.email;
        abrirModal('modal-excluir-usuario');
    }

    if (formExcluir) {
        formExcluir.addEventListener('submit', async (event) => {
            event.preventDefault();
            exibirErroModal(excluirErro, '');
            const id = Number(excluirId.value);

            btnConfirmarExclusao.disabled = true;
            btnConfirmarExclusao.textContent = 'Excluindo...';
            try {
                const resp = await postJson(`/api/admin/usuarios/${id}/excluir`, {});
                usuarios = usuarios.filter((u) => Number(u.id) !== id);
                renderizarTabela();
                fecharModal('modal-excluir-usuario');
                exibirFeedback('success', resp.mensagem || 'Usuário excluído com sucesso.');
            } catch (err) {
                exibirErroModal(excluirErro, err.message);
            } finally {
                btnConfirmarExclusao.disabled = false;
                btnConfirmarExclusao.textContent = 'Excluir conta';
            }
        });
    }

    // Modal 4: Criar Usuário
    const btnAbrirCriar = document.getElementById('btn-abrir-modal-criar');
    const formCriar = document.getElementById('form-criar-usuario');
    const criarErro = document.getElementById('criar-erro');
    const btnSalvarCriar = document.getElementById('btn-salvar-criar');

    if (btnAbrirCriar) {
        btnAbrirCriar.addEventListener('click', () => {
            exibirErroModal(criarErro, '');
            if (formCriar) formCriar.reset();
            const ativoInput = document.getElementById('criar-ativo');
            if (ativoInput) ativoInput.checked = true;
            abrirModal('modal-criar-usuario');
        });
    }

    if (formCriar) {
        formCriar.addEventListener('submit', async (event) => {
            event.preventDefault();
            exibirErroModal(criarErro, '');

            const nome = document.getElementById('criar-nome').value.trim();
            const email = document.getElementById('criar-email').value.trim();
            const papel = document.getElementById('criar-papel').value;
            const ativo = document.getElementById('criar-ativo').checked;
            const senha = document.getElementById('criar-senha').value;
            const confirmarSenha = document.getElementById('criar-confirmar-senha').value;

            if (senha !== confirmarSenha) {
                exibirErroModal(criarErro, 'A confirmação da senha não confere.');
                return;
            }

            btnSalvarCriar.disabled = true;
            btnSalvarCriar.textContent = 'Criando...';
            try {
                const resp = await postJson('/api/admin/usuarios', {
                    nome,
                    email,
                    papel,
                    ativo,
                    senha,
                    confirmar_senha: confirmarSenha,
                });
                if (resp.usuario) {
                    usuarios.push(resp.usuario);
                }
                renderizarTabela();
                fecharModal('modal-criar-usuario');
                exibirFeedback('success', resp.mensagem || 'Usuário criado com sucesso.');
            } catch (err) {
                exibirErroModal(criarErro, err.message);
            } finally {
                btnSalvarCriar.disabled = false;
                btnSalvarCriar.textContent = 'Criar usuário';
            }
        });
    }

    // Delegação de clique nos 3 botões de ação da tabela
    tbody.addEventListener('click', (event) => {
        const btn = event.target.closest('button[data-action]');
        if (!btn || btn.disabled) return;
        const usuario = encontrarUsuario(btn.dataset.userId);
        if (!usuario) return;

        const acao = btn.dataset.action;
        if (acao === 'ficha') abrirModalFicha(usuario);
        else if (acao === 'permissoes') abrirModalPermissoes(usuario);
        else if (acao === 'excluir') abrirModalExcluir(usuario);
    });

    // Eventos de pesquisa, ordenação alfabética, filtros e paginação
    function aplicarFiltros() {
        paginaAtual = 1;
        renderizarTabela();
    }

    if (inputBusca) inputBusca.addEventListener('input', aplicarFiltros);
    if (selectOrdem) selectOrdem.addEventListener('change', aplicarFiltros);
    if (selectPapel) selectPapel.addEventListener('change', aplicarFiltros);
    if (selectStatus) selectStatus.addEventListener('change', aplicarFiltros);

    alphaButtons.forEach((btn) => {
        btn.addEventListener('click', () => {
            if (btn.disabled) return;
            letraAtiva = btn.dataset.alphaLetter || '';
            paginaAtual = 1;
            renderizarTabela();
        });
    });

    if (paginacaoControles) {
        paginacaoControles.addEventListener('click', (event) => {
            const btn = event.target.closest('button[data-page-target]');
            if (!btn || btn.disabled) return;
            const destino = Number(btn.dataset.pageTarget);
            if (!Number.isFinite(destino) || destino < 1 || destino === paginaAtual) return;
            paginaAtual = destino;
            renderizarTabela();
            const cardTabela = tbody.closest('.station-card');
            if (cardTabela && cardTabela.getBoundingClientRect().top < 0) {
                cardTabela.scrollIntoView({ behavior: 'smooth', block: 'start' });
            }
        });
    }

    if (btnLimparFiltros) {
        btnLimparFiltros.addEventListener('click', () => {
            if (inputBusca) {
                inputBusca.value = '';
                inputBusca.dispatchEvent(new Event('change'));
            }
            if (selectPapel) selectPapel.value = '';
            if (selectStatus) selectStatus.value = '';
            if (selectOrdem) selectOrdem.value = 'nome_asc';
            letraAtiva = '';
            paginaAtual = 1;
            renderizarTabela();
        });
    }

    renderizarTabela();
})();
