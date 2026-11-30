/* Shared navigation: keyboard access, active page, and a working mobile menu. */
document.addEventListener('DOMContentLoaded', () => {
  const header = document.querySelector('.site-nav');
  const nav = header?.querySelector('nav');
  if (!header || !nav) return;
  nav.setAttribute('aria-label', 'Main navigation');
  const main = document.querySelector('main');
  if (main) {
    if (!main.id) main.id = 'main-content';
    main.setAttribute('tabindex', '-1');
    const skip = document.createElement('a');
    skip.className = 'skip-link'; skip.href = '#' + main.id;
    skip.textContent = 'Skip to content'; document.body.prepend(skip);
  }
  let toggle = header.querySelector('.nav-toggle');
  if (!toggle) {
    toggle = document.createElement('button'); toggle.className = 'nav-toggle';
    toggle.textContent = '☰'; header.insertBefore(toggle, nav);
  }
  toggle.type = 'button'; nav.id = 'main-navigation';
  toggle.setAttribute('aria-controls', nav.id);
  const setOpen = open => {
    header.classList.toggle('mobile-open', open);
    toggle.setAttribute('aria-expanded', String(open));
    toggle.setAttribute('aria-label', open ? 'Close navigation' : 'Open navigation');
  };
  setOpen(false);
  toggle.addEventListener('click', () => setOpen(!header.classList.contains('mobile-open')));
  nav.addEventListener('click', event => { if (event.target.closest('a')) setOpen(false); });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && header.classList.contains('mobile-open')) {
      setOpen(false); toggle.focus();
    }
  });
  document.addEventListener('click', event => { if (!header.contains(event.target)) setOpen(false); });
  const page = location.pathname.replace(/index\.html$/, '').replace(/\/$/, '');
  nav.querySelectorAll('a').forEach(link => {
    const url = new URL(link.href, location.href);
    if (!url.hash && url.pathname.replace(/index\.html$/, '').replace(/\/$/, '') === page) {
      link.setAttribute('aria-current', 'page');
    }
  });
  document.querySelectorAll('.table-wrap').forEach(box => {
    box.tabIndex = 0; box.setAttribute('role', 'region');
    box.setAttribute('aria-label', 'Scrollable data table');
  });
  const status = document.getElementById('home-api-status');
  if (status) {
    fetch(`${window.TOOLTRUTH_CONFIG.API_BASE_URL}/healthz`, {signal: AbortSignal.timeout(12000)})
      .then(r => { if (!r.ok) throw Error(); status.textContent = 'Verification API reachable'; })
      .catch(() => {
        status.textContent = 'API unavailable · try the demo again shortly';
        document.getElementById('home-api-health').classList.add('health-offline');
      });
  }
});
