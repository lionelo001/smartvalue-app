// ── COMPTE GRATUIT (facultatif) ──────────────────────────
let account = { connected: false };

const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Erreur, réessayez');
  return data;
}

function showAccountButtons() {
  document.querySelectorAll('#account-btn, #account-chip').forEach(b => {
    b.classList.toggle('on', account.connected);
    b.textContent = account.connected ? 'Mon espace' : 'Mon compte';
  });
}

function refreshFavButtons() {
  document.querySelectorAll('[data-fav]').forEach(b => {
    const on = isFav(b.dataset.fav);
    b.classList.toggle('on', on); b.textContent = on ? '★ Suivie' : '☆ Suivre';
  });
}

async function loadAccount() {
  try { account = await api('/api/account/me'); } catch (e) { return; }
  showAccountButtons();
  if (!account.connected) return;
  const params = new URLSearchParams(location.search);
  if (params.has('connecte')) {
    // Première arrivée : les favoris déjà gardés sur l'appareil rejoignent le compte.
    try { account.favs = (await api('/api/account/favs', {add: getFavs()})).favs; } catch (e) {}
    history.replaceState(null, '', '/app');
    showToast('Vous êtes connecté');
  }
  setFavs(account.favs);
  refreshFavButtons();
}

// Arrivée depuis l'email du samedi.
async function openFromEmail() {
  await loadAccount();
  if (!new URLSearchParams(location.search).has('espace')) return;
  history.replaceState(null, '', '/app');
  if (!account.connected) return openLogin();
  // On attend le classement, sinon il remplacerait Mon espace.
  for (let i = 0; i < 40 && !state.results.length; i++) await new Promise(r => setTimeout(r, 500));
  showAccount();
}

function closeModal() { document.getElementById('alert-overlay')?.remove(); }
function openModal(html) {
  closeModal();
  const o = document.createElement('div');
  o.id = 'alert-overlay';
  o.onclick = e => { if (e.target === o) closeModal(); };
  o.innerHTML = html;
  document.body.appendChild(o);
}

function openLogin() {
  openModal(`<form class="alert-box" onsubmit="sendLink(event)">
    <div class="alert-title">Retrouvez vos actions partout</div>
    <div class="alert-note">Favoris et alertes sur tous vos appareils. C'est gratuit, sans mot de passe.</div>
    <label>Votre adresse email<input id="login-email" type="email" required autocomplete="email"></label>
    <div class="alert-msg" id="login-msg"></div>
    <button class="alert-btn" id="login-send" type="submit">Recevoir mon lien de connexion</button>
    <button class="export-btn" type="button" onclick="closeModal()">Continuer sans compte</button>
    <a class="account-link" href="/confidentialite">Confidentialité : ce que nous gardons</a></form>`);
}

async function sendLink(e) {
  e.preventDefault();
  const msg = document.getElementById('login-msg'), btn = document.getElementById('login-send');
  btn.disabled = true; msg.textContent = 'Envoi…';
  try {
    await api('/api/account/login', {email: document.getElementById('login-email').value});
    msg.textContent = '✓ Ouvrez l\'email reçu (regardez aussi les spams) et touchez « Me connecter ».';
    if (typeof gtag !== 'undefined') gtag('event', 'login_requested');
  } catch (err) { msg.textContent = err.message; btn.disabled = false; }
}

function accountClick() {
  if (!account.connected) return openLogin();
  showAccount();
}

async function showAccount() {
  await loadAccount();
  if (!account.connected) return openLogin();
  if (document.getElementById('tab-scanner-content') && !document.getElementById('tab-scanner-content').classList.contains('active')) fabGo('scanner');
  const favRows = account.favs.map(t => {
    const r = (state.all || []).find(x => x.Ticker === t);
    return `<button type="button" class="account-row" data-open="${esc(t)}">
      <span><b>${esc(r ? (r['Société'] || t) : t)}</b><small>${r ? esc(verdict(r.Score || 0)[0]) : 'Touchez pour voir la fiche'}</small></span>
      <span class="account-right">${r ? esc(fmtPrice(r)) + changeHtml(r) : '→'}</span></button>`;
  }).join('') || '<div class="account-empty">Touchez « ☆ Suivre » sur une action pour la garder ici.</div>';
  const alertRows = account.alerts.map(a => `<div class="account-row">
      <span><b>${esc(a.ticker)} à ${a.target.toLocaleString('fr-FR', {minimumFractionDigits:2, maximumFractionDigits:2})} ${esc(a.currency)}</b><small>${a.confirmed ? 'Active' : 'À activer depuis l\'email reçu'}</small></span>
      <span class="account-actions"><button type="button" class="export-btn" data-edit="${esc(a.id)}">Modifier</button><button type="button" class="export-btn" data-del="${esc(a.id)}" aria-label="Supprimer l'alerte ${esc(a.ticker)}">✕</button></span></div>`
  ).join('') || '<div class="account-empty">Aucune alerte. Touchez « 🔔 M\'alerter » sur une action.</div>';
  const area = document.getElementById('results-area');
  area.innerHTML = `<div class="account">
    <div class="results-meta"><div class="results-count">Mon espace · ${esc(account.email)}</div><button class="export-btn" id="account-back">← Classement</button></div>
    <h2>Mes favoris</h2><div class="account-box">${favRows}</div>
    <h2>Mes alertes</h2><div class="account-box">${alertRows}</div>
    <h2>Mon résumé</h2><div class="account-box">
      <label class="account-row">Me l'envoyer chaque samedi<input type="checkbox" id="digest-box"${account.digest ? ' checked' : ''}></label>
      <button type="button" class="account-row" id="digest-sample"><span>Recevoir un exemple maintenant</span><span>→</span></button></div>
    <div class="account-footer"><button type="button" class="account-link" id="account-logout">Se déconnecter</button><button type="button" class="account-link" id="account-delete">Supprimer mon compte</button></div>
    <a class="account-link" href="/confidentialite">Confidentialité</a></div>`;
  area.querySelector('#account-back').onclick = () => restoreResults();
  area.querySelector('#account-logout').onclick = logout;
  area.querySelector('#digest-box').onchange = async e => {
    const box = e.target;
    try {
      account.digest = (await api('/api/account/digest', {on: box.checked})).digest;
      showToast(account.digest ? 'Résumé activé pour le samedi' : 'Résumé arrêté');
    } catch (err) { box.checked = !box.checked; showToast(err.message); }
  };
  area.querySelector('#digest-sample').onclick = async e => {
    const btn = e.currentTarget;
    btn.disabled = true; showToast('Préparation de l\'email…');
    try { await api('/api/account/digest/sample', {}); showToast('Exemple envoyé, regardez vos emails'); }
    catch (err) { showToast(err.message); btn.disabled = false; }
  };
  area.querySelector('#account-delete').onclick = deleteAccount;
  area.querySelectorAll('[data-open]').forEach(b => b.onclick = () => searchTicker(b.dataset.open));
  area.querySelectorAll('[data-edit]').forEach(b => b.onclick = () => editAlert(account.alerts.find(a => a.id === b.dataset.edit)));
  area.querySelectorAll('[data-del]').forEach(b => b.onclick = () => removeAlert(b.dataset.del));
  area.scrollIntoView({behavior:'smooth', block:'start'});
}

function editAlert(a) {
  openModal(`<form class="alert-box" id="edit-form">
    <div class="alert-title">🔔 Alerte ${esc(a.ticker)}</div>
    <label>Me prévenir à ce prix ou moins (${esc(a.currency)})<input id="edit-price" inputmode="decimal" required value="${a.target.toFixed(2)}"></label>
    <div class="alert-msg" id="edit-msg"></div>
    <button class="alert-btn" type="submit">Enregistrer</button>
    <button class="export-btn" type="button" onclick="closeModal()">Fermer</button></form>`);
  document.getElementById('edit-form').onsubmit = async e => {
    e.preventDefault();
    const target = parseFloat(document.getElementById('edit-price').value.replace(',', '.'));
    if (!(target > 0)) { document.getElementById('edit-msg').textContent = 'Prix invalide'; return; }
    try { await api('/api/account/alerts/update', {id: a.id, target}); closeModal(); showAccount(); }
    catch (err) { document.getElementById('edit-msg').textContent = err.message; }
  };
}

async function removeAlert(id) {
  if (!confirm('Supprimer cette alerte ?')) return;
  try { await api('/api/account/alerts/delete', {id}); showAccount(); } catch (err) { showToast(err.message); }
}

// Les favoris appartiennent au compte : ils quittent l'appareil à la déconnexion.
function forgetAccount(message) {
  account = { connected: false };
  setFavs([]);
  showAccountButtons();
  restoreResults();
  showToast(message);
}

async function logout() {
  try { await api('/api/account/logout', {}); forgetAccount('Vous êtes déconnecté'); } catch (err) { showToast(err.message); }
}

async function deleteAccount() {
  if (!confirm('Supprimer votre compte ? Votre email, vos favoris et vos alertes seront effacés.')) return;
  try { await api('/api/account/delete', {}); forgetAccount('Compte supprimé'); } catch (err) { showToast(err.message); }
}

// Favoris : envoyés au compte, ou proposition de compte au premier favori.
const toggleFavOnDevice = window.toggleFav;
window.toggleFav = function (t, e) {
  toggleFavOnDevice(t, e);
  const on = isFav(t);
  if (account.connected) {
    api('/api/account/favs', on ? {add:[t]} : {remove:[t]})
      .then(d => { account.favs = d.favs; })
      .catch(() => showToast('Favori non enregistré sur le compte'));
    return;
  }
  let asked = false;
  try { asked = !!localStorage.getItem('sv_account_asked'); localStorage.setItem('sv_account_asked', '1'); } catch (err) {}
  if (on && !asked) {
    openModal(`<div class="alert-box">
      <div class="alert-title">Garder vos favoris sur tous vos appareils ?</div>
      <div class="alert-note">Un compte gratuit, juste avec votre email, sans mot de passe.</div>
      <button class="alert-btn" type="button" onclick="openLogin()">Créer mon compte gratuit</button>
      <button class="export-btn" type="button" onclick="closeModal()">Plus tard</button></div>`);
  }
};

const openAlertForm = window.openAlert;
window.openAlert = function (ticker, price, currency) {
  openAlertForm(ticker, price, currency);
  if (account.connected) document.getElementById('alert-email').value = account.email;
};

openFromEmail();
