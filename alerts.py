"""
Alertes de prix SmartValue : inscription confirmée par email, vérification toutes les 30 min.
"""
from __future__ import annotations
import html
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from scanner_core import SmartValueScanner

SITE = "https://www.smartvaluescanner.com"
DATA_DIR = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH", ".")
ALERTS_FILE = os.path.join(DATA_DIR, "alerts.json")

PENDING_TTL = 48 * 3600          # sans confirmation : effacée après 48 h
ACTIVE_TTL = 365 * 24 * 3600     # alerte jamais déclenchée : effacée après 1 an
CHECK_INTERVAL = 1800
MAX_PER_EMAIL = 5
MAX_TOTAL = 500
MAX_CONFIRMATIONS_PER_DAY = 50   # protège le quota d'envoi Brevo
MAIL_COOLDOWN = 120              # secondes entre deux confirmations vers une même adresse

TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,14}$")
EMAIL_RE = re.compile(r"^[^@\s,;<>\"']+@[^@\s,;<>\"']+\.[A-Za-z]{2,}$")

router = APIRouter()
_lock = threading.RLock()
_sent_log: list[tuple[float, str]] = []


def _load() -> dict:
    try:
        with open(ALERTS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def _save(alerts: dict) -> None:
    tmp = ALERTS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(alerts, f, ensure_ascii=False)
    os.replace(tmp, ALERTS_FILE)


def _purge(alerts: dict) -> dict:
    now = time.time()
    return {
        k: a for k, a in alerts.items()
        if now - a["created"] < (ACTIVE_TTL if a["confirmed"] else PENDING_TTL)
    }


def get_quote(ticker: str):
    """Prix et devise tels qu'ils sont affichés sur le site."""
    r = SmartValueScanner(api_key=os.environ.get("FMP_API_KEY", "")).scan_ticker(ticker)
    if not r or not r.get("Prix") or r["Prix"] <= 0:
        return None
    return float(r["Prix"]), str(r.get("Devise") or "")


def send_email(to: str, subject: str, body: str) -> bool:
    key = os.environ.get("BREVO_API_KEY", "")
    if not key:
        return False
    sender = os.environ.get("SENDER_EMAIL", "newsletter@smartvaluescanner.com")
    try:
        r = requests.post(
            "https://api.brevo.com/v3/smtp/email",
            headers={"api-key": key, "Content-Type": "application/json"},
            json={"sender": {"name": "SmartValue Scanner", "email": sender},
                  "to": [{"email": to}], "subject": subject, "htmlContent": body},
            timeout=10,
        )
        if r.status_code in (200, 201):
            return True
        print(f"[Alertes] Envoi refusé par Brevo : {r.status_code}")
    except Exception as e:
        print(f"[Alertes] Erreur d'envoi : {type(e).__name__}")
    return False


def _page(title: str, text: str, extra: str = "") -> HTMLResponse:
    return HTMLResponse(f"""<!DOCTYPE html><html lang="fr"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">
<title>{title} — SmartValue</title></head>
<body style="margin:0;background:#0F1117;color:#F1F5F9;font-family:-apple-system,Segoe UI,sans-serif;">
<div style="max-width:420px;margin:15vh auto;padding:24px;text-align:center;">
<h1 style="font-size:1.3rem;">{title}</h1><p style="color:#B0B8CC;line-height:1.6;">{text}</p>{extra}
<p><a href="{SITE}/app" style="color:#3B82F6;">Retour au scanner</a></p></div></body></html>""")


def _button(action: str, token: str, label: str) -> str:
    return (f'<form method="post" action="{action}"><input type="hidden" name="token" value="{html.escape(token)}">'
            f'<button style="padding:12px 22px;border:0;border-radius:10px;background:#3B82F6;color:#fff;font-weight:700;">{label}</button></form>')


class AlertRequest(BaseModel):
    email: str
    ticker: str
    target: float


def confirmation_email(ticker: str, target: float, currency: str, price: float, token: str):
    """Bouton tout en haut et heure unique : sinon Gmail replie le lien sous « message entier »."""
    hour = datetime.now(ZoneInfo("Europe/Brussels")).strftime("%d/%m à %H:%M:%S")
    cur = html.escape(currency)
    body = (f'<p style="margin:0 0 18px"><a href="{SITE}/alertes/confirmer?token={token}" '
            'style="display:inline-block;padding:16px 28px;background:#2563EB;color:#ffffff;'
            f'border-radius:10px;font-weight:700;font-size:18px;text-decoration:none">Activer mon alerte {ticker}</a></p>'
            f"<p>Prévenez-moi quand <b>{ticker}</b> passe à <b>{target:.2f} {cur}</b> ou moins "
            f"(cours au {hour} : {price:.2f}).</p>"
            f'<p style="color:#888">Si ce n\'est pas vous, ignorez cet email : rien ne sera activé. ({hour})</p>')
    return f"Activez votre alerte {ticker} à {target:.2f} {currency} ({hour[-8:-3]})", body


@router.post("/api/alerts")
def create_alert(req: AlertRequest, request: Request):
    import accounts  # import tardif : accounts dépend de ce module
    email = req.email.strip().lower()
    # Adresse déjà prouvée par la connexion au compte : pas d'email de confirmation.
    origin = request.headers.get("origin")
    verified = accounts.session_email(request) == email and (not origin or origin.split("//")[-1] == request.headers.get("host"))
    ticker = req.ticker.strip().upper()
    if len(email) > 254 or not EMAIL_RE.match(email):
        raise HTTPException(400, "Adresse email invalide")
    if not TICKER_RE.match(ticker):
        raise HTTPException(400, "Action inconnue")
    if not (0 < req.target < 1e9):
        raise HTTPException(400, "Prix invalide")

    quote = get_quote(ticker)
    if not quote:
        raise HTTPException(404, "Prix indisponible pour cette action, réessayez plus tard")
    price, currency = quote
    if req.target >= price:
        raise HTTPException(400, f"Choisissez un prix sous le cours actuel ({price:.2f} {currency})")

    now = time.time()
    with _lock:
        _sent_log[:] = [s for s in _sent_log if now - s[0] < 86400]
        if not verified and len(_sent_log) >= MAX_CONFIRMATIONS_PER_DAY:
            raise HTTPException(429, "Trop de demandes aujourd'hui, réessayez demain")
        if not verified and any(e == email and now - t < MAIL_COOLDOWN for t, e in _sent_log):
            raise HTTPException(429, "Patientez deux minutes avant une nouvelle alerte")
        alerts = _purge(_load())
        same = [k for k, a in alerts.items() if a["email"] == email and a["ticker"] == ticker]
        for k in same:
            if verified or not alerts[k]["confirmed"]:
                del alerts[k]
        if sum(a["email"] == email for a in alerts.values()) >= MAX_PER_EMAIL:
            raise HTTPException(429, f"Maximum {MAX_PER_EMAIL} alertes par adresse")
        if len(alerts) >= MAX_TOTAL:
            raise HTTPException(429, "Les alertes sont complètes pour le moment")
        token = secrets.token_urlsafe(24)
        alerts[token] = {"email": email, "ticker": ticker, "target": round(req.target, 4),
                         "currency": currency, "created": now, "confirmed": verified}
        _save(alerts)
        if not verified:
            _sent_log.append((now, email))

    if verified:
        return {"success": True, "confirmed": True}

    subject, body = confirmation_email(ticker, req.target, currency, price, token)
    if not send_email(email, subject, body):
        with _lock:
            alerts = _load()
            alerts.pop(token, None)
            _save(alerts)
        raise HTTPException(502, "L'email n'a pas pu être envoyé, réessayez plus tard")
    return {"success": True}


# La page de confirmation demande un clic : les antivirus qui ouvrent les liens n'activent rien.
@router.get("/alertes/confirmer")
def confirm_page(token: str = ""):
    a = _load().get(token)
    if not a:
        return _page("Lien expiré", "Cette alerte n'existe plus. Recréez-la depuis le scanner.")
    return _page("Confirmer l'alerte", f"{a['ticker']} à {a['target']:.2f} {html.escape(a['currency'])} ou moins.",
                 _button("/alertes/confirmer", token, "Activer mon alerte"))


@router.post("/alertes/confirmer")
def confirm(token: str = Form("")):
    with _lock:
        alerts = _purge(_load())
        a = alerts.get(token)
        if not a:
            return _page("Lien expiré", "Cette alerte n'existe plus. Recréez-la depuis le scanner.")
        a["confirmed"] = True
        _save(alerts)
    return _page("Alerte activée ✓", f"Vous recevrez un email quand {a['ticker']} passera à "
                 f"{a['target']:.2f} {html.escape(a['currency'])} ou moins.",
                 f'<p><a href="{SITE}/alertes/supprimer?token={html.escape(token)}" style="color:#8892A8;">Annuler cette alerte</a></p>')


@router.get("/alertes/supprimer")
def delete_page(token: str = ""):
    if token not in _load():
        return _page("Alerte supprimée", "Cette alerte n'est plus active.")
    return _page("Supprimer l'alerte", "Vous ne recevrez plus rien pour cette alerte.",
                 _button("/alertes/supprimer", token, "Supprimer"))


@router.post("/alertes/supprimer")
def delete(token: str = Form("")):
    with _lock:
        alerts = _load()
        if alerts.pop(token, None) is not None:
            _save(alerts)
    return _page("Alerte supprimée", "Votre adresse a été retirée de cette alerte.")


def check_alerts() -> int:
    """Envoie les alertes atteintes. Retourne le nombre d'emails partis."""
    with _lock:
        alerts = _purge(_load())
        _save(alerts)
    active = {k: a for k, a in alerts.items() if a["confirmed"]}
    sent = 0
    for ticker in sorted({a["ticker"] for a in active.values()}):
        try:
            quote = get_quote(ticker)
        except Exception as e:
            print(f"[Alertes] Prix indisponible pour {ticker} : {type(e).__name__}")
            continue
        if not quote:
            continue
        price, currency = quote
        for token, a in active.items():
            if a["ticker"] != ticker or a["currency"] != currency or price > a["target"]:
                continue
            with _lock:
                if token not in _load():   # annulée entre-temps
                    continue
            body = (f"<p><b>{ticker}</b> est à <b>{price:.2f} {html.escape(currency)}</b>, "
                    f"sous votre seuil de {a['target']:.2f}.</p>"
                    f'<p><a href="{SITE}/?q={ticker}">Voir l\'analyse</a></p>'
                    "<p style=\"color:#888\">Cette alerte ne sera envoyée qu'une fois. "
                    "Ceci n'est pas un conseil en investissement.</p>")
            if send_email(a["email"], f"{ticker} a atteint votre prix de {a['target']:.2f} {currency}", body):
                sent += 1
                with _lock:
                    current = _load()
                    current.pop(token, None)
                    _save(current)
    return sent


def run_checker():
    while True:
        time.sleep(CHECK_INTERVAL)
        try:
            n = check_alerts()
            if n:
                print(f"[Alertes] {n} alerte(s) envoyée(s)")
        except Exception as e:
            print(f"[Alertes] Erreur : {type(e).__name__}")
