(function () {
    try {
        if (window.innerWidth >= 1024 && localStorage.getItem('ete_sidebar_collapsed') === '1') {
            document.documentElement.classList.add('sidebar-collapsed');
        }
    } catch (_err) {
        // Ignora bloqueios de localStorage em modos de privacidade restritos
    }
})();
