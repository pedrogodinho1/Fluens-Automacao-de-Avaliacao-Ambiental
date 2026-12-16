document.addEventListener('DOMContentLoaded', function () {
    initPasswordToggles();
    initPasswordConfirmValidation();

    /**
     * Alterna visibilidade de campos de senha (type password/text) e troca os ícones Lucide.
     */
    function initPasswordToggles() {
        document.querySelectorAll('[data-toggle-password]').forEach(function (btn) {
            const targetId = btn.getAttribute('data-toggle-password');
            const input = targetId ? document.getElementById(targetId) : null;
            if (!input) return;

            const eyeOpen = btn.querySelector('[data-eye-open]');
            const eyeClosed = btn.querySelector('[data-eye-closed]');

            btn.addEventListener('click', function () {
                const mostrar = input.type === 'password';
                input.type = mostrar ? 'text' : 'password';
                btn.setAttribute('aria-pressed', mostrar ? 'true' : 'false');
                btn.setAttribute('aria-label', mostrar ? 'Ocultar senha' : 'Mostrar senha');
                btn.setAttribute('title', mostrar ? 'Ocultar senha' : 'Mostrar senha');
                if (eyeOpen) eyeOpen.classList.toggle('hidden', mostrar);
                if (eyeClosed) eyeClosed.classList.toggle('hidden', !mostrar);
                input.focus();
            });
        });
    }

    /**
     * Valida correspondência entre senha e confirmação antes do envio do formulário.
     */
    function initPasswordConfirmValidation() {
        document.querySelectorAll('[data-password-confirm]').forEach(function (confirmInput) {
            const baseId = confirmInput.getAttribute('data-password-confirm');
            const baseInput = baseId ? document.getElementById(baseId) : null;
            if (!baseInput) return;

            function validar() {
                if (confirmInput.value && confirmInput.value !== baseInput.value) {
                    confirmInput.setCustomValidity('A confirmação de senha não confere.');
                } else {
                    confirmInput.setCustomValidity('');
                }
            }

            baseInput.addEventListener('input', validar);
            confirmInput.addEventListener('input', validar);
        });
    }
});
