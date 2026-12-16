(function () {
    try {
        if (document.body && document.body.dataset.clearLoader === 'true') {
            sessionStorage.removeItem('fluens_nav_loading');
            return;
        }
        if (sessionStorage.getItem('fluens_nav_loading') === '1') {
            const el = document.getElementById('page-loader');
            if (el) {
                el.hidden = false;
                el.classList.add('visible');
                el.setAttribute('aria-busy', 'true');
            }
        }
    } catch (_err) {
        // Ignora bloqueios de sessionStorage em modos de privacidade restritos
    }
})();
