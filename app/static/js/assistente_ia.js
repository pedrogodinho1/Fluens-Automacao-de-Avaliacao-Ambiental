document.addEventListener('DOMContentLoaded', function () {
    const root = document.getElementById('ia-app');
    if (!root) return;

    const csrfToken = root.dataset.csrfToken || '';
    const urlPerguntar = root.dataset.urlPerguntar || '/api/ia/perguntar';
    const urlDiagnostico = root.dataset.urlDiagnostico || '/api/ia/diagnostico';
    const urlLimpar = root.dataset.urlLimpar || '/api/ia/limpar';

    const selectCampanha = document.getElementById('ia-filtro-campanha');
    const chatForm = document.getElementById('ia-chat-form');
    const inputPergunta = document.getElementById('ia-pergunta-input');
    const btnEnviar = document.getElementById('btn-enviar-pergunta');
    const btnEnviarLabel = document.getElementById('btn-pergunta-label');
    const chatContainer = document.getElementById('ia-chat-mensagens');
    const btnLimpar = document.getElementById('btn-limpar-chat');
    const btnDiag = document.getElementById('btn-gerar-diagnostico');
    const btnDiagLabel = document.getElementById('btn-diagnostico-label');
    const diagBox = document.getElementById('ia-diagnostico-box');
    const diagTexto = document.getElementById('ia-diagnostico-texto');
    const diagMeta = document.getElementById('ia-diagnostico-meta');
    const erroBanner = document.getElementById('ia-erro-banner');
    const erroTexto = document.getElementById('ia-erro-texto');

    function mostrarErro(msg) {
        if (!erroBanner || !erroTexto) return;
        erroTexto.textContent = msg || 'Ocorreu um erro ao consultar a Inteligência Artificial.';
        erroBanner.classList.remove('hidden');
    }

    function ocultarErro() {
        if (erroBanner) erroBanner.classList.add('hidden');
    }

    function horaAtual() {
        const agora = new Date();
        return agora.toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' });
    }

    function removerEstadoVazio() {
        const vazio = document.getElementById('ia-chat-vazio');
        if (vazio) vazio.remove();
    }

    /**
     * Renderiza uma nova bolha no histórico de chat utilizando apenas nós DOM
     * e textContent para prevenir injeção de HTML (XSS) nas respostas da IA.
     */
    function adicionarBolha(role, texto, modelo) {
        if (!chatContainer) return;
        removerEstadoVazio();

        const linha = document.createElement('div');
        linha.className = role === 'user' ? 'flex justify-end' : 'flex justify-start';

        const card = document.createElement('div');
        if (role === 'user') {
            card.className = 'max-w-[85%] rounded-xl bg-[#971E84] text-white px-4 py-2.5 text-xs sm:text-sm leading-relaxed shadow-xs';
        } else {
            card.className = 'max-w-[90%] rounded-xl bg-white border border-slate-200 text-slate-800 px-4 py-3 text-xs sm:text-sm leading-relaxed shadow-xs';
            const cab = document.createElement('div');
            cab.className = 'text-[10px] font-mono text-[#971E84] font-semibold mb-1';
            cab.textContent = modelo ? `Assistente IA (${modelo})` : 'Assistente IA';
            card.appendChild(cab);
        }

        const corpo = document.createElement('div');
        corpo.className = 'whitespace-pre-line';
        corpo.textContent = texto;
        card.appendChild(corpo);

        const hora = document.createElement('div');
        hora.className = role === 'user'
            ? 'text-[10px] opacity-80 font-mono mt-1 text-right'
            : 'text-[10px] text-slate-400 font-mono mt-1.5';
        hora.textContent = horaAtual();
        card.appendChild(hora);

        linha.appendChild(card);
        chatContainer.appendChild(linha);
        chatContainer.scrollTop = chatContainer.scrollHeight;
        return linha;
    }

    /**
     * Envia a pergunta ao endpoint JSON da IA com cabeçalho CSRF e trava o botão
     * enquanto aguarda a resposta para evitar envios duplicados.
     */
    async function enviarPergunta(textoPergunta) {
        const pergunta = (textoPergunta || '').trim();
        if (!pergunta) return;
        if (btnEnviar && btnEnviar.disabled) return;

        ocultarErro();
        adicionarBolha('user', pergunta);
        if (inputPergunta) inputPergunta.value = '';

        const carregandoEl = adicionarBolha('assistant', 'Analisando os dados ambientais...', '');
        if (btnEnviar) btnEnviar.disabled = true;
        if (btnEnviarLabel) btnEnviarLabel.textContent = 'Pensando...';

        try {
            const resp = await fetch(urlPerguntar, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRF-Token': csrfToken,
                    'X-Requested-With': 'XMLHttpRequest',
                },
                body: JSON.stringify({
                    pergunta: pergunta,
                    codigo_laudo: selectCampanha ? selectCampanha.value : 'todas',
                }),
            });
            const dados = await resp.json().catch(() => ({}));
            if (carregandoEl) carregandoEl.remove();

            if (!resp.ok || !dados.sucesso) {
                mostrarErro(dados.erro || 'Não foi possível obter resposta da IA.');
                return;
            }
            adicionarBolha('assistant', dados.resposta, dados.modelo || '');
        } catch (_err) {
            if (carregandoEl) carregandoEl.remove();
            mostrarErro('Erro de comunicação com o servidor ao consultar a IA.');
        } finally {
            if (btnEnviar) btnEnviar.disabled = false;
            if (btnEnviarLabel) btnEnviarLabel.textContent = 'Enviar';
            if (inputPergunta) inputPergunta.focus();
        }
    }

    if (chatForm) {
        chatForm.addEventListener('submit', function (e) {
            e.preventDefault();
            enviarPergunta(inputPergunta ? inputPergunta.value : '');
        });
    }

    document.querySelectorAll('[data-ia-sugestao]').forEach(function (btn) {
        btn.addEventListener('click', function () {
            if (btn.disabled) return;
            const sugestao = btn.getAttribute('data-ia-sugestao') || '';
            if (inputPergunta && !inputPergunta.disabled) {
                inputPergunta.value = sugestao;
                enviarPergunta(sugestao);
            }
        });
    });

    if (btnDiag) {
        btnDiag.addEventListener('click', async function () {
            if (btnDiag.disabled) return;
            ocultarErro();
            btnDiag.disabled = true;
            if (btnDiagLabel) btnDiagLabel.textContent = 'Gerando diagnóstico...';

            try {
                const resp = await fetch(urlDiagnostico, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRF-Token': csrfToken,
                        'X-Requested-With': 'XMLHttpRequest',
                    },
                    body: JSON.stringify({
                        codigo_laudo: selectCampanha ? selectCampanha.value : 'todas',
                    }),
                });
                const dados = await resp.json().catch(() => ({}));
                if (!resp.ok || !dados.sucesso) {
                    mostrarErro(dados.erro || 'Não foi possível gerar o diagnóstico.');
                    return;
                }
                if (diagTexto) diagTexto.textContent = dados.diagnostico || '';
                if (diagMeta) {
                    diagMeta.textContent = `${dados.provedor_nome || 'IA'} (${dados.modelo || ''}) - ${dados.gerado_em || ''}`;
                }
                if (diagBox) diagBox.classList.remove('hidden');
            } catch (_err) {
                mostrarErro('Erro de comunicação ao gerar diagnóstico com IA.');
            } finally {
                btnDiag.disabled = false;
                if (btnDiagLabel) btnDiagLabel.textContent = 'Gerar Diagnóstico Executivo';
            }
        });
    }

    if (btnLimpar) {
        btnLimpar.addEventListener('click', async function () {
            ocultarErro();
            try {
                const resp = await fetch(urlLimpar, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRF-Token': csrfToken,
                        'X-Requested-With': 'XMLHttpRequest',
                    },
                    body: JSON.stringify({}),
                });
                if (!resp.ok) {
                    mostrarErro('Não foi possível limpar o histórico da conversa.');
                    return;
                }
                if (chatContainer) {
                    const vazio = document.createElement('div');
                    vazio.id = 'ia-chat-vazio';
                    vazio.className = 'text-center py-8 text-xs text-slate-500 space-y-1';
                    const p1 = document.createElement('p');
                    p1.className = 'font-semibold text-slate-700';
                    p1.textContent = 'Conversa limpa. Pronto para novas perguntas!';
                    vazio.appendChild(p1);
                    chatContainer.replaceChildren(vazio);
                }
            } catch (_err) {
                mostrarErro('Não foi possível limpar o histórico da conversa.');
            }
        });
    }

    if (chatContainer) {
        chatContainer.scrollTop = chatContainer.scrollHeight;
    }
});
