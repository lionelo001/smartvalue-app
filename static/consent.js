/* Accord avant Google Analytics : rien n'est chargé tant que la personne n'a pas accepté. */
(function () {
  var ID = 'G-M4S6VSF3W5', KEY = 'sv_consent', SIX_MONTHS = 183 * 864e5;
  var accepted = false, loaded = false;
  window.dataLayer = window.dataLayer || [];
  window.gtag = function () { if (accepted) window.dataLayer.push(arguments); };

  function read() {
    try {
      var c = JSON.parse(localStorage.getItem(KEY));
      return c && Date.now() - c.t < SIX_MONTHS ? c.v : null;
    } catch (e) { return null; }
  }
  function load() {
    accepted = true;
    window['ga-disable-' + ID] = false;
    if (loaded) return;
    loaded = true;
    window.gtag('js', new Date());
    window.gtag('config', ID);
    var s = document.createElement('script');
    s.async = true;
    s.src = 'https://www.googletagmanager.com/gtag/js?id=' + ID;
    document.head.appendChild(s);
  }
  function forget() {
    accepted = false;
    window['ga-disable-' + ID] = true;
    var host = location.hostname.split('.').slice(-2).join('.');
    document.cookie.split(';').forEach(function (c) {
      var name = c.split('=')[0].trim();
      if (name.indexOf('_ga') !== 0) return;
      ['', '; domain=.' + host, '; domain=' + location.hostname].forEach(function (d) {
        document.cookie = name + '=; Max-Age=0; path=/' + d;
      });
    });
  }
  function banner() {
    var box = document.createElement('div');
    box.id = 'sv-consent';
    box.setAttribute('role', 'dialog');
    box.setAttribute('aria-label', 'Cookies');
    box.style.cssText = 'position:fixed;left:0;right:0;bottom:0;z-index:10001;background:#1A1D27;color:#F1F5F9;' +
      'border-top:1px solid #2E3348;padding:12px 16px;font:14px/1.45 -apple-system,Segoe UI,Roboto,sans-serif;' +
      'display:flex;flex-wrap:wrap;gap:10px 16px;align-items:center;justify-content:center';
    var text = document.createElement('div');
    text.style.cssText = 'flex:1 1 260px;max-width:520px';
    text.innerHTML = 'Acceptez-vous les cookies de Google Analytics, pour compter les visites ? ' +
      '<a href="/confidentialite" style="color:#93C5FD">En savoir plus</a>';
    box.appendChild(text);
    var buttons = document.createElement('div');
    buttons.style.cssText = 'display:flex;gap:10px';
    [['Refuser', 'non'], ['Accepter', 'oui']].forEach(function (choice) {
      var b = document.createElement('button');
      b.type = 'button';
      b.textContent = choice[0];
      b.style.cssText = 'min-width:120px;padding:10px 16px;border-radius:10px;border:1px solid #93C5FD;' +
        'background:transparent;color:#F1F5F9;font:700 14px inherit;cursor:pointer';
      b.onclick = function () {
        try { localStorage.setItem(KEY, JSON.stringify({ v: choice[1], t: Date.now() })); } catch (e) {}
        if (choice[1] === 'oui') load(); else forget();
        box.remove();
        document.body.style.paddingBottom = '';
      };
      buttons.appendChild(b);
    });
    box.appendChild(buttons);
    document.body.appendChild(box);
    document.body.style.paddingBottom = box.offsetHeight + 'px';
  }

  var choice = read();
  if (choice === 'oui') load(); else forget();
  if (!choice || /[?&]cookies=1/.test(location.search)) {
    if (document.body) banner(); else document.addEventListener('DOMContentLoaded', banner);
  }
})();
