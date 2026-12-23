document.addEventListener('DOMContentLoaded', function () {
    initSidebar();
    initConfirmForms();
    initPageLoader();
    initFlashAlerts();
    initDropzone('arquivo-excel', 'dropzone-excel', 'file-card-excel', 'file-name-excel', 'file-size-excel', 'btn-clear-excel');
    initDropzone('arquivo-pdf', 'dropzone-pdf', 'file-card-pdf', 'file-name-pdf', 'file-size-pdf', 'btn-clear-pdf');
    initSearchClearButtons();
    initTableFilters();
    initUploadSubmitFeedback();

    /**
     * Controla o menu lateral: drawer no mobile e recolhimento persistido no desktop.
     */
    function initSidebar() {
        const sidebar = document.getElementById('app-sidebar');
        if (!sidebar) return;

        const openBtn = document.getElementById('sidebar-mobile-open');
        const closeBtn = document.getElementById('sidebar-mobile-close');
        const backdrop = document.getElementById('sidebar-backdrop');
        const collapseBtn = document.getElementById('sidebar-collapse-btn');
        const desktopMq = window.matchMedia('(min-width: 1024px)');
        let backdropTimer = null;

        function safeLocalSet(chave, valor) {
            try {
                localStorage.setItem(chave, valor);
            } catch (_err) {
                return;
            }
        }

        function atualizarBotaoRecolher() {
            if (!collapseBtn) return;
            const recolhido = document.documentElement.classList.contains('sidebar-collapsed');
            const texto = recolhido ? 'Expandir menu lateral' : 'Recolher menu lateral';
            collapseBtn.setAttribute('aria-expanded', recolhido ? 'false' : 'true');
            collapseBtn.setAttribute('aria-label', texto);
            collapseBtn.setAttribute('title', texto);
        }

        function abrirDrawer() {
            clearTimeout(backdropTimer);
            sidebar.classList.add('sidebar-open');
            if (backdrop) {
                backdrop.hidden = false;
                requestAnimationFrame(function () {
                    backdrop.classList.add('visible');
                });
            }
            if (openBtn) openBtn.setAttribute('aria-expanded', 'true');
            document.body.style.overflow = 'hidden';
        }

        function fecharDrawer() {
            if (!sidebar.classList.contains('sidebar-open')) return;
            sidebar.classList.remove('sidebar-open');
            if (backdrop) {
                backdrop.classList.remove('visible');
                backdropTimer = setTimeout(function () {
                    backdrop.hidden = true;
                }, 200);
            }
            if (openBtn) openBtn.setAttribute('aria-expanded', 'false');
            document.body.style.overflow = '';
        }

        if (openBtn) {
            openBtn.addEventListener('click', abrirDrawer);
        }
        if (closeBtn) {
            closeBtn.addEventListener('click', fecharDrawer);
        }
        if (backdrop) {
            backdrop.addEventListener('click', fecharDrawer);
        }

        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape') {
                fecharDrawer();
            }
        });

        function handleViewportChange(e) {
            if (e.matches) {
                fecharDrawer();
            }
        }
        if (typeof desktopMq.addEventListener === 'function') {
            desktopMq.addEventListener('change', handleViewportChange);
        }

        if (collapseBtn) {
            atualizarBotaoRecolher();
            collapseBtn.addEventListener('click', function () {
                const recolhido = document.documentElement.classList.toggle('sidebar-collapsed');
                safeLocalSet('fluens_sidebar_collapsed', recolhido ? '1' : '0');
                atualizarBotaoRecolher();
                setTimeout(function () {
                    window.dispatchEvent(new Event('resize'));
                }, 220);
            });
        }

        requestAnimationFrame(function () {
            document.documentElement.classList.add('sidebar-ready');
        });
    }

    /**
     * Exibe confirmação via atributo data-confirm, sem interpolar dados do servidor em handlers inline (XSS).
     */
    function initConfirmForms() {
        document.addEventListener('submit', function (e) {
            const form = e.target;
            if (!form || !form.dataset || !form.dataset.confirm) return;
            if (!window.confirm(form.dataset.confirm)) {
                e.preventDefault();
            }
        });
    }

    function safeSessionGet(chave) {
        try {
            return sessionStorage.getItem(chave);
        } catch (_err) {
            return null;
        }
    }

    function safeSessionSet(chave, valor) {
        try {
            sessionStorage.setItem(chave, valor);
        } catch (_err) {
            return;
        }
    }

    function safeSessionRemove(chave) {
        try {
            sessionStorage.removeItem(chave);
        } catch (_err) {
            return;
        }
    }

    /**
     * Controla o overlay de carregamento durante navegação entre páginas,
     * envio de formulários e atualizações dinâmicas via API.
     */
    function initPageLoader() {
        const overlay = document.getElementById('page-loader');
        if (!overlay) return;

        let hideTimer = null;

        function show() {
            clearTimeout(hideTimer);
            overlay.hidden = false;
            overlay.setAttribute('aria-busy', 'true');
            overlay.classList.add('visible');
        }

        function hide(suave) {
            clearTimeout(hideTimer);
            safeSessionRemove('fluens_nav_loading');
            overlay.classList.remove('visible');
            overlay.setAttribute('aria-busy', 'false');
            if (suave) {
                hideTimer = setTimeout(() => {
                    overlay.hidden = true;
                }, 200);
            } else {
                overlay.hidden = true;
            }
        }

        window.FluensLoader = { show, hide };

        if (safeSessionGet('fluens_nav_loading') === '1') {
            hideTimer = setTimeout(() => hide(true), 220);
        }

        document.addEventListener('click', function (e) {
            if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) {
                return;
            }
            const link = e.target.closest('a[href]');
            if (!link) return;
            const href = link.getAttribute('href') || '';
            if (
                !href ||
                href.startsWith('#') ||
                href.startsWith('javascript:') ||
                link.hasAttribute('download') ||
                link.target === '_blank' ||
                href.endsWith('/pdf')
            ) {
                return;
            }
            try {
                const url = new URL(link.href, window.location.origin);
                if (url.origin !== window.location.origin) return;
                if (url.pathname === window.location.pathname && url.search === window.location.search) return;
            } catch (_err) {
                return;
            }
            safeSessionSet('fluens_nav_loading', '1');
            show();
        });

        document.addEventListener('submit', function (e) {
            if (e.defaultPrevented) return;
            safeSessionSet('fluens_nav_loading', '1');
            show();
        });

        window.addEventListener('pageshow', function (e) {
            if (e.persisted || safeSessionGet('fluens_nav_loading') === '1') {
                hide(false);
            }
        });
    }

    /**
     * Mantém o último arquivo válido selecionado caso o usuário abra o seletor e cancele.
     */
    function initDropzone(inputId, dropzoneId, cardId, nameId, sizeId, clearBtnId) {
        const input = document.getElementById(inputId);
        const dropzone = document.getElementById(dropzoneId);
        const card = document.getElementById(cardId);
        const nameEl = document.getElementById(nameId);
        const sizeEl = document.getElementById(sizeId);
        const clearBtn = document.getElementById(clearBtnId);

        if (!input || !dropzone) return;

        let ultimoArquivoValido = null;

        ['dragenter', 'dragover'].forEach(eventName => {
            dropzone.addEventListener(eventName, function (e) {
                e.preventDefault();
                e.stopPropagation();
                dropzone.classList.add('drag-active');
            }, false);
        });

        dropzone.addEventListener('dragleave', function (e) {
            e.preventDefault();
            e.stopPropagation();
            if (!e.relatedTarget || !dropzone.contains(e.relatedTarget)) {
                dropzone.classList.remove('drag-active');
            }
        }, false);

        dropzone.addEventListener('drop', function (e) {
            e.preventDefault();
            e.stopPropagation();
            dropzone.classList.remove('drag-active');
            const files = e.dataTransfer ? e.dataTransfer.files : null;
            if (files && files.length > 0) {
                ultimoArquivoValido = files[0];
                if (typeof DataTransfer !== 'undefined') {
                    const dt = new DataTransfer();
                    dt.items.add(files[0]);
                    input.files = dt.files;
                } else {
                    input.files = files;
                }
                updateFileDisplay(files[0]);
            }
        }, false);

        input.addEventListener('change', function () {
            if (this.files && this.files.length > 0) {
                ultimoArquivoValido = this.files[0];
                updateFileDisplay(this.files[0]);
            } else if (ultimoArquivoValido && typeof DataTransfer !== 'undefined') {
                const dt = new DataTransfer();
                dt.items.add(ultimoArquivoValido);
                this.files = dt.files;
                updateFileDisplay(ultimoArquivoValido);
            } else {
                clearFile();
            }
        });

        if (clearBtn) {
            clearBtn.addEventListener('click', function (e) {
                e.preventDefault();
                e.stopPropagation();
                input.click();
            });
        }

        function updateFileDisplay(file) {
            if (card && nameEl) {
                nameEl.textContent = file.name;
                if (sizeEl) {
                    const sizeInKB = (file.size / 1024).toFixed(1);
                    const sizeInMB = (file.size / (1024 * 1024)).toFixed(2);
                    sizeEl.textContent = file.size > 1024 * 1024 ? `${sizeInMB} MB` : `${sizeInKB} KB`;
                }
                card.classList.add('visible');
            }
        }

        function clearFile() {
            ultimoArquivoValido = null;
            input.value = '';
            if (card) {
                card.classList.remove('visible');
            }
        }
    }

    function initTableFilters() {
        document.querySelectorAll('[data-table-filter]').forEach(function (input) {
            const targetId = input.getAttribute('data-table-filter');
            const table = document.getElementById(targetId);
            if (!table) return;

            input.addEventListener('input', function () {
                const termo = input.value.trim().toLowerCase();
                table.querySelectorAll('tbody tr[data-searchable="true"]').forEach(function (tr) {
                    const ocultoPorCampanha = tr.dataset.campanhaHidden === 'true';
                    const visivel = !ocultoPorCampanha && (!termo || (tr.textContent || '').toLowerCase().includes(termo));
                    tr.style.display = visivel ? '' : 'none';
                    const next = tr.nextElementSibling;
                    if (next && next.hasAttribute('data-detail-row')) {
                        next.style.display = visivel ? '' : 'none';
                    }
                });
            });
        });
    }

    /**
     * Fecha alertas flash automaticamente após 10 segundos e cancela o timer se fechados manualmente.
     */
    function initFlashAlerts() {
        const AUTO_DISMISS_MS = 10000;

        function fecharAlerta(alerta) {
            if (!alerta || alerta.dataset.closing === '1') return;
            alerta.dataset.closing = '1';
            alerta.style.opacity = '0';
            alerta.style.transform = 'translateY(-4px)';
            setTimeout(function () {
                alerta.remove();
            }, 180);
        }

        document.querySelectorAll('[data-flash-alert]').forEach(function (alerta) {
            const timer = setTimeout(function () {
                fecharAlerta(alerta);
            }, AUTO_DISMISS_MS);

            const btn = alerta.querySelector('[data-flash-dismiss]');
            if (btn) {
                btn.addEventListener('click', function () {
                    clearTimeout(timer);
                    fecharAlerta(alerta);
                });
            }
        });

        document.querySelectorAll('[data-dismiss-target]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                const alvo = document.getElementById(btn.dataset.dismissTarget);
                if (alvo) alvo.classList.add('hidden');
            });
        });
    }

    /**
     * Substitui o X nativo do navegador por um botão Lucide discreto em todas as barras de pesquisa.
     */
    function initSearchClearButtons() {
        const SVG_X =
            '<svg xmlns="http://www.w3.org/2000/svg" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
            '<line x1="18" y1="6" x2="6" y2="18"/>' +
            '<line x1="6" y1="6" x2="18" y2="18"/>' +
            '</svg>';

        document.querySelectorAll('input[type="search"]').forEach(function (input) {
            if (input.dataset.customClear === '1') return;
            input.dataset.customClear = '1';

            let container = input.parentElement;
            const jaPosicionado = container && (
                container.classList.contains('relative') ||
                container.classList.contains('search-input-wrap')
            );

            if (!jaPosicionado && container) {
                const wrap = document.createElement('span');
                wrap.className = 'search-input-wrap';
                if (input.classList.contains('w-full')) {
                    wrap.classList.add('w-full');
                }
                if (input.classList.contains('sm:w-64')) {
                    wrap.classList.add('sm:w-64');
                }
                container.insertBefore(wrap, input);
                wrap.appendChild(input);
                container = wrap;
            }

            if (!container) return;
            input.classList.add('search-input-with-clear');

            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'search-clear-btn';
            btn.setAttribute('aria-label', 'Limpar pesquisa');
            btn.setAttribute('title', 'Limpar pesquisa');
            btn.innerHTML = SVG_X;
            btn.hidden = !input.value;
            container.appendChild(btn);

            function sincronizarVisibilidade() {
                btn.hidden = !input.value;
            }

            input.addEventListener('input', sincronizarVisibilidade);
            input.addEventListener('change', sincronizarVisibilidade);
            input.addEventListener('search', sincronizarVisibilidade);

            btn.addEventListener('click', function () {
                input.value = '';
                sincronizarVisibilidade();
                input.dispatchEvent(new Event('input', { bubbles: true }));
                input.focus();
            });
        });
    }

    /**
     * Desabilita o botão de envio e exibe indicador de processamento para evitar cliques duplicados.
     * Reabilita automaticamente ao voltar pelo histórico do navegador (bfcache).
     */
    function initUploadSubmitFeedback() {
        const forms = document.querySelectorAll('form[data-upload-form]');
        forms.forEach(function (form) {
            const btn = form.querySelector('button[type="submit"]');
            const label = btn ? btn.querySelector('[data-submit-label]') : null;
            if (label && !label.dataset.originalLabel) {
                label.dataset.originalLabel = label.textContent;
            }
            form.addEventListener('submit', function (e) {
                if (e.defaultPrevented || !btn) return;
                btn.disabled = true;
                btn.classList.add('opacity-70', 'cursor-not-allowed');
                if (label) {
                    label.textContent = form.dataset.loadingText || 'Processando...';
                }
            });
        });

        window.addEventListener('pageshow', function () {
            forms.forEach(function (form) {
                const btn = form.querySelector('button[type="submit"]');
                if (!btn) return;
                btn.disabled = false;
                btn.classList.remove('opacity-70', 'cursor-not-allowed');
                const label = btn.querySelector('[data-submit-label]');
                if (label && label.dataset.originalLabel) {
                    label.textContent = label.dataset.originalLabel;
                }
            });
        });
    }
});
