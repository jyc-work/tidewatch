(() => {
  const root = document.documentElement;
  const key = 'tidewatch_theme';
  const valid = value => value === 'light' || value === 'dark';
  function save(value) {
    try {
      document.cookie = key + '=' + value + '; Path=/; Max-Age=31536000; SameSite=Lax' +
        (location.protocol === 'https:' ? '; Secure' : '');
      localStorage.setItem('theme', value);
    } catch {
      // The theme still applies to this page when storage is unavailable.
    }
  }
  function apply(value) {
    const changed = root.dataset.theme !== value;
    root.dataset.theme = value;
    const button = document.querySelector('[data-theme-toggle]');
    if (button) {
      const label = value === 'light' ? button.dataset.themeDark : button.dataset.themeLight;
      button.setAttribute('aria-label', label);
      button.title = label;
    }
    if (changed) document.dispatchEvent(new Event('tidewatch-theme-change'));
  }
  function restore() {
    let theme;
    try {
      theme = document.cookie.split(';').map(item => item.trim()).find(item => item.startsWith(key + '='))?.slice(key.length + 1);
      if (!valid(theme)) {
        theme = localStorage.getItem('theme');
        if (valid(theme)) save(theme);
      }
    } catch {
      theme = root.dataset.theme;
    }
    apply(valid(theme) ? theme : 'dark');
  }
  restore();
  window.addEventListener('pageshow', restore);
  window.addEventListener('focus', restore);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) restore(); });
  document.addEventListener('DOMContentLoaded', () => {
    restore();
    document.querySelector('[data-theme-toggle]')?.addEventListener('click', () => {
      const theme = root.dataset.theme === 'light' ? 'dark' : 'light';
      save(theme);
      apply(theme);
    });
    const nav = document.querySelector('.site-nav');
    if (!nav) return;
    const shell = nav.parentElement;
    const update = () => {
      shell.toggleAttribute('data-scroll-right', nav.scrollWidth - nav.clientWidth - nav.scrollLeft > 1);
    };
    function revealActive() {
      const active = nav.querySelector('.active');
      if (active) {
        const right = nav.getBoundingClientRect().right;
        const offset = active.getBoundingClientRect().right - right + 16;
        if (offset > 0 && nav.scrollWidth > nav.clientWidth) nav.scrollLeft += offset;
      }
      update();
    }
    nav.addEventListener('scroll', update, {passive: true});
    new ResizeObserver(update).observe(nav);
    revealActive();
  });
})();
