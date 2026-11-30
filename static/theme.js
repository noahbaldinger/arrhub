/* Applies the saved theme before the page paints (dark, light, or auto = follow the system). */
(function () {
  function pick() {
    var saved = 'dark';
    try { saved = JSON.parse(localStorage.getItem('arrhub.theme')) || 'dark'; } catch (e) { /* default */ }
    if (saved === 'auto') saved = window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
    return saved;
  }
  window.applyTheme = function () {
    var t = pick();
    document.documentElement.setAttribute('data-theme', t);
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', t === 'light' ? '#e8e8e8' : '#202020');
  };
  window.applyTheme();
  if (window.matchMedia) {
    var mq = window.matchMedia('(prefers-color-scheme: light)');
    if (mq.addEventListener) mq.addEventListener('change', window.applyTheme);
  }
})();
