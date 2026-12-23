"""
Comptes gratuits SmartValue : connexion par lien email (sans mot de passe),
favoris synchronisés et gestion des alertes.
"""
from __future__ import annotations
import hashlib
import html
import json
import os
import re
import secrets
import threading
import time
from urllib.parse import urlsplit

from fastapi import APIRouter, Form, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

import alerts

ACCOUNTS_FILE = os.path.join(alerts.DATA_DIR, "accounts.json")
COOKIE = "sv_session"
LINK_TTL = 30 * 60
SESSION_TTL = 180 * 24 * 3600
MAX_USERS = 2000
MAX_FAVS = 50
MAX_LINKS_PER_DAY = 100      # protège le quota d'envoi Brevo
MAX_LINKS_PER_IP_HOUR = 10
LINK_COOLDOWN = 60

router = APIRouter()
_lock = threading.RLock()
_sent_log: list[tuple[float, str, str]] = []   # (heure, email, ip), en mémoire seulement


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _load() -> dict:
    try:
        with open(ACCOUNTS_FILE, "r", encoding="utf-8") as f:
            db = json.load(f)
    except FileNotFoundError:
        db = {}
    for key in ("users", "links", "sessions"):
        db.setdefault(key, {})
    now = time.time()
    db["links"] = {k: v for k, v in db["links"].items() if now - v["created"] < LINK_TTL}
    db["sessions"] = {k: v for k, v in db["sessions"].items() if now - v["created"] < SESSION_TTL}
    return db


def _save(db: dict) -> None:
    tmp = ACCOUNTS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False)
    os.replace(tmp, ACCOUNTS_FILE)


def _same_origin(request: Request) -> None:
    """Refuse les envois venant d'un autre site."""
    origin = request.headers.get("origin")
    if origin and origin != "null" and urlsplit(origin).netloc != request.headers.get("host"):
        raise HTTPException(403, "Demande refusée")


def session_email(request: Request) -> str | None:
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    s = _load()["sessions"].get(_hash(token))
    return s["email"] if s else None


def _require(request: Request) -> str:
    _same_origin(request)
    email = session_email(request)
    if not email:
        raise HTTPException(401, "Connectez-vous à votre compte")
    return email


def _clean(tickers: list[str]) -> list[str]:
    out = []
    for t in tickers:
        t = t.strip().upper()
        if alerts.TICKER_RE.match(t) and t not in out:
            out.append(t)
    return out


class LoginRequest(BaseModel):
    email: str


class FavsRequest(BaseModel):
    add: list[str] = []
    remove: list[str] = []


class AlertChange(BaseModel):
    id: str
    target: float | None = None


@router.post("/api/account/login")
def request_link(req: LoginRequest, request: Request):
    _same_origin(request)
    email = req.email.strip().lower()
    if len(email) > 254 or not alerts.EMAIL_RE.match(email):
        raise HTTPException(400, "Adresse email invalide")
    ip = request.headers.get("x-real-ip") or (request.client.host if request.client else "")
    now = time.time()
    token = secrets.token_urlsafe(32)
    with _lock:
        _sent_log[:] = [s for s in _sent_log if now - s[0] < 86400]
        if any(e == email and now - t < LINK_COOLDOWN for t, e, _ in _sent_log):
            raise HTTPException(429, "Un lien vient de partir, patientez une minute")
        if sum(i == ip and now - t < 3600 for t, _, i in _sent_log) >= MAX_LINKS_PER_IP_HOUR:
            raise HTTPException(429, "Trop de demandes, réessayez plus tard")
        if len(_sent_log) >= MAX_LINKS_PER_DAY:
            raise HTTPException(429, "Trop de demandes aujourd'hui, réessayez demain")
        db = _load()
        if email not in db["users"] and len(db["users"]) >= MAX_USERS:
            raise HTTPException(429, "Les inscriptions sont complètes pour le moment")
        db["links"][_hash(token)] = {"email": email, "created": now}
        _save(db)
        _sent_log.append((now, email, ip))

    body = (f'<p style="margin:0 0 18px"><a href="{alerts.SITE}/compte/connexion?token={token}" '
            'style="display:inline-block;padding:16px 28px;background:#2563EB;color:#ffffff;'
            'border-radius:10px;font-weight:700;font-size:18px;text-decoration:none">Me connecter à SmartValue</a></p>'
            "<p>Ce lien fonctionne une seule fois, pendant 30 minutes.</p>"
            '<p style="color:#888">Si ce n\'est pas vous, ignorez cet email.</p>')
    hour = time.strftime("%H:%M:%S", time.gmtime())
    if not alerts.send_email(email, "Votre lien de connexion SmartValue",
                             body + f'<p style="color:#888;font-size:11px">Réf. {hour}</p>'):
        with _lock:
            db = _load()
            db["links"].pop(_hash(token), None)
            _save(db)
        raise HTTPException(502, "L'email n'a pas pu être envoyé, réessayez plus tard")
    return {"success": True}


# Un clic est demandé : les antivirus qui ouvrent les liens ne consomment rien.
@router.get("/compte/connexion")
def link_page(token: str = ""):
    link = _load()["links"].get(_hash(token))
    if not link:
        return alerts._page("Lien expiré", "Ce lien a déjà servi ou a plus de 30 minutes. Demandez-en un nouveau.")
    return alerts._page("Connexion", f"Vous allez vous connecter avec {html.escape(link['email'])}.",
                        alerts._button("/compte/connexion", token, "Me connecter"))


@router.post("/compte/connexion")
def open_session(request: Request, token: str = Form("")):
    _same_origin(request)
    with _lock:
        db = _load()
        link = db["links"].pop(_hash(token), None)
        if not link:
            return alerts._page("Lien expiré", "Ce lien a déjà servi ou a plus de 30 minutes. Demandez-en un nouveau.")
        email = link["email"]
        db["users"].setdefault(email, {"created": time.time(), "favs": []})
        session = secrets.token_urlsafe(32)
        db["sessions"][_hash(session)] = {"email": email, "created": time.time()}
        _save(db)
    response = RedirectResponse("/app?connecte=1", status_code=303)
    response.set_cookie(COOKIE, session, max_age=SESSION_TTL, httponly=True, secure=True, samesite="lax")
    return response


@router.get("/api/account/me")
def me(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    email = session_email(request)
    if not email:
        return {"connected": False}
    user = _load()["users"].get(email)
    if user is None:
        return {"connected": False}
    with alerts._lock:
        mine = [{"id": k, "ticker": a["ticker"], "target": a["target"], "currency": a["currency"],
                 "confirmed": a["confirmed"]}
                for k, a in alerts._purge(alerts._load()).items() if a["email"] == email]
    return {"connected": True, "email": email, "favs": user["favs"], "digest": bool(user.get("digest")),
            "alerts": sorted(mine, key=lambda a: a["ticker"])}


@router.post("/api/account/favs")
def change_favs(req: FavsRequest, request: Request):
    email = _require(request)
    with _lock:
        db = _load()
        user = db["users"].get(email)
        if user is None:
            raise HTTPException(401, "Connectez-vous à votre compte")
        gone = set(_clean(req.remove))
        favs = [t for t in user["favs"] if t not in gone]
        favs += [t for t in _clean(req.add) if t not in favs]
        user["favs"] = favs[:MAX_FAVS]
        _save(db)
    return {"favs": user["favs"]}


def _own_alert(data: dict, alert_id: str, email: str) -> dict:
    a = data.get(alert_id)
    if not a or a["email"] != email:
        raise HTTPException(404, "Alerte introuvable")
    return a


@router.post("/api/account/alerts/update")
def update_alert(req: AlertChange, request: Request):
    email = _require(request)
    if req.target is None or not (0 < req.target < 1e9):
        raise HTTPException(400, "Prix invalide")
    ticker = _own_alert(alerts._load(), req.id, email)["ticker"]
    quote = alerts.get_quote(ticker)
    if not quote:
        raise HTTPException(404, "Prix indisponible pour cette action, réessayez plus tard")
    if req.target >= quote[0]:
        raise HTTPException(400, f"Choisissez un prix sous le cours actuel ({quote[0]:.2f} {quote[1]})")
    with alerts._lock:
        data = alerts._load()
        _own_alert(data, req.id, email)["target"] = round(req.target, 4)
        alerts._save(data)
    return {"success": True}


@router.post("/api/account/alerts/delete")
def delete_alert(req: AlertChange, request: Request):
    email = _require(request)
    with alerts._lock:
        data = alerts._load()
        _own_alert(data, req.id, email)
        del data[req.id]
        alerts._save(data)
    return {"success": True}


@router.post("/api/account/logout")
def logout(request: Request, response: Response):
    _same_origin(request)
    token = request.cookies.get(COOKIE)
    if token:
        with _lock:
            db = _load()
            db["sessions"].pop(_hash(token), None)
            _save(db)
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="lax")
    return {"success": True}


@router.post("/api/account/delete")
def delete_account(request: Request, response: Response):
    email = _require(request)
    with alerts._lock:
        data = alerts._load()
        alerts._save({k: a for k, a in data.items() if a["email"] != email})
    with _lock:
        db = _load()
        db["users"].pop(email, None)
        for key in ("links", "sessions"):
            db[key] = {k: v for k, v in db[key].items() if v["email"] != email}
        _save(db)
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="lax")
    return {"success": True}


@router.get("/confidentialite")
def privacy():
    items = "".join(f"<li style='margin-bottom:10px'>{t}</li>" for t in (
        "<b>Ce que nous gardons pour un compte :</b> votre adresse email, vos actions favorites et vos alertes de prix.",
        "<b>Pourquoi :</b> vous connecter, retrouver vos favoris et vous envoyer les alertes demandées.",
        "<b>Résumé du samedi :</b> envoyé seulement si vous cochez la case. Vous pouvez l'arrêter depuis chaque email.",
        "<b>Connexion :</b> un cookie garde votre session ouverte jusqu'à 6 mois. Il disparaît si vous vous déconnectez.",
        "<b>Qui traite ces données :</b> Railway (hébergement du site) et Brevo (envoi des emails). Nous ne les vendons pas.",
        "<b>Mesure d'audience :</b> Google Analytics compte les visites, avec des cookies, seulement si vous acceptez. "
        "<a href='/app?cookies=1' style='color:#93C5FD'>Changer mon choix</a>.",
        "<b>Effacer :</b> « Supprimer mon compte » efface votre email, vos favoris et vos alertes. "
        "La lettre hebdomadaire est une inscription séparée, avec son propre lien de désinscription.",
        "<b>Une question, une copie de vos données :</b> contact@smartvaluescanner.com.",
    ))
    return alerts._page("Confidentialité", "",
                        f"<ul style='text-align:left;color:#B0B8CC;line-height:1.6;padding-left:18px'>{items}</ul>")
