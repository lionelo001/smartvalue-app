"""
Résumé du samedi : les favoris de la personne, envoyé seulement si elle l'a demandé.
"""
from __future__ import annotations
import html
import os
import secrets
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Form, HTTPException, Request
from pydantic import BaseModel

import accounts
import alerts
from scanner_core import SmartValueScanner

TZ = ZoneInfo("Europe/Brussels")
MAX_PER_DAY = 150          # protège le quota d'envoi Brevo
MAX_SAMPLES_PER_DAY = 2
CHECK_INTERVAL = 600

router = APIRouter()
_samples: list[tuple[float, str]] = []
_attempts: list[float] = []


def verdict(score: float) -> str:
    return "Très solide" if score >= 75 else "Solide" if score >= 60 else "Correct" if score >= 40 else "Fragile"


def _rows() -> dict:
    """Actions déjà analysées par le site."""
    from main import _cache
    return {r["Ticker"]: r for r in _cache.get("results", [])}


def _row(ticker: str, rows: dict):
    if ticker in rows:
        return rows[ticker]
    try:
        return SmartValueScanner(api_key=os.environ.get("FMP_API_KEY", "")).scan_ticker(ticker)
    except Exception as e:
        print(f"[Résumé] Analyse indisponible pour {ticker} : {type(e).__name__}")
        return None


def weekly_change(ticker: str):
    """Variation en % sur 7 jours, ou None."""
    try:
        import pandas as pd
        import yfinance as yf
        stock = yf.Ticker(ticker)
        close = stock.history(period="1mo")["Close"].dropna()
        last, day = float(close.iloc[-1]), close.index[-1]
        # La dernière séance manque parfois dans l'historique : le dernier cours coté fait foi.
        meta = stock.history_metadata or {}
        price, when = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
        if price and when:
            when = pd.Timestamp(when, unit="s", tz="UTC") if isinstance(when, (int, float)) else pd.Timestamp(when)
            when = when.tz_convert(close.index.tz)
            if when.normalize() >= day.normalize():
                last, day = float(price), when.normalize()
        before = close[close.index <= day - timedelta(days=7)]
        return float((last / before.iloc[-1] - 1) * 100)
    except Exception:
        return None


def _name(row: dict, ticker: str) -> str:
    """Nom lisible : retire le mot coupé des noms trop longs."""
    name = row.get("Société") or ticker
    if name.endswith(("…", "...")):
        name = name.rstrip(".…").rsplit(" ", 1)[0]
    return name


def snapshot(favs: list[str]) -> dict:
    rows = _rows()
    return {t: verdict(rows[t].get("Score") or 0) for t in favs if t in rows}


def _pct(v: float) -> str:
    v = round(v, 1)
    return ("+" if v > 0 else "−" if v < 0 else "") + f"{abs(v):.1f}".replace(".", ",") + " %"


def build(user: dict, my_alerts: list[dict], week: int, unsub: str):
    """Retourne (sujet, contenu, nouvelles notes) ou None s'il n'y a rien à dire."""
    rows = _rows()
    lines, notes, old = [], {}, user.get("snapshot", {})
    for t in user["favs"]:
        r = _row(t, rows)
        if not r:
            continue
        notes[t] = verdict(r.get("Score") or 0)
        lines.append({"t": t, "name": _name(r, t), "chg": weekly_change(t),
                      "note": notes[t], "was": old.get(t), "sector": r.get("Secteur")})
    if not lines:
        return None
    lines.sort(key=lambda x: (x["chg"] is None, -(x["chg"] or 0)))
    esc = html.escape
    table = ""
    for x in lines:
        chg = x["chg"]
        color = "#374151" if chg is None or round(chg, 1) == 0 else "#15803D" if chg > 0 else "#B91C1C"
        table += (f'<tr><td style="padding:10px 0;border-bottom:1px solid #E5E7EB"><b>{esc(x["name"])}</b><br>'
                  f'<span style="color:#4B5563;font-size:13px">{x["note"]}</span></td>'
                  f'<td style="padding:10px 0;border-bottom:1px solid #E5E7EB;text-align:right;color:{color};font-weight:700">'
                  f'{"—" if chg is None else _pct(chg)}</td></tr>')

    extra = []
    changed = [f'<b>{esc(x["name"])}</b> passe de {x["was"]} à {x["note"]}.' for x in lines if x["was"] and x["was"] != x["note"]]
    if changed:
        extra.append(("La note a changé", "<br>".join(changed)))

    near = {}
    for a in my_alerts:
        r = rows.get(a["ticker"])
        price = r.get("Prix") if r else None
        if price and r.get("Devise") == a["currency"] and a["target"] < price <= a["target"] * 1.05:
            near.setdefault((a["ticker"], a["currency"]), []).append(a["target"])
    if near:
        texts = []
        for (t, currency), targets in near.items():
            values = " et ".join(f"{v:.2f}".replace(".", ",") for v in sorted(targets, reverse=True))
            word = "vos alertes" if len(targets) > 1 else "votre alerte"
            texts.append(f"{esc(_name(rows[t], t))} se rapproche de {word} à {values}&nbsp;{esc(currency)}.")
        extra.append(("À surveiller", "<br>".join(texts)))

    sectors = {x["sector"] for x in lines}
    ideas = sorted((r for t, r in rows.items() if t not in user["favs"] and r.get("Secteur") in sectors
                    and (r.get("Score") or 0) >= 60), key=lambda r: -r["Score"])[:3]
    if ideas:
        r = ideas[week % len(ideas)]
        extra.append(("Une découverte", f'<a href="{alerts.SITE}/?q={esc(r["Ticker"])}"><b>{esc(_name(r, r["Ticker"]))}</b></a>, '
                      f'notée « {verdict(r["Score"])} », dans un secteur que vous suivez.'))

    moves = [x for x in lines if x["chg"] is not None and round(x["chg"], 1) != 0]
    words = []
    if moves and moves[0]["chg"] > 0:
        words.append(f'{moves[0]["name"].split()[0].rstrip(",")} monte')
    if moves and moves[-1]["chg"] < 0:
        words.append(f'{moves[-1]["name"].split()[0].rstrip(",")} baisse')
    subject = "Votre semaine : " + (", ".join(words) if words else "vos favoris")

    blocks = "".join(f'<div style="background:#EFF6FF;border-radius:12px;padding:14px;margin-top:14px">'
                     f'<div style="color:#1D4ED8;font-weight:700;font-size:14px">{title}</div>{text}</div>'
                     for title, text in extra)
    body = ('<div style="max-width:480px;margin:0 auto;font-family:-apple-system,Segoe UI,sans-serif;color:#111827">'
            f'<p>Voici vos actions suivies, sur les 7 derniers jours.</p><table width="100%" style="border-collapse:collapse">{table}</table>'
            f'{blocks}<p style="margin:20px 0"><a href="{alerts.SITE}/app?espace=1" style="display:inline-block;padding:14px 26px;'
            'background:#2563EB;color:#ffffff;border-radius:10px;font-weight:700;text-decoration:none">Voir mon espace</a></p>'
            '<p style="color:#4B5563;font-size:12px">Information générale, pas un conseil en investissement.<br>'
            f'<a href="{alerts.SITE}/resume/arret?token={unsub}">Ne plus recevoir ce résumé</a></p></div>')
    return subject, body, notes


def _alerts_of(email: str) -> list[dict]:
    with alerts._lock:
        return [a for a in alerts._purge(alerts._load()).values() if a["email"] == email and a["confirmed"]]


def _set_user(email: str, **values) -> None:
    with accounts._lock:
        db = accounts._load()
        if email in db["users"]:       # compte peut-être supprimé entre-temps
            db["users"][email].update(values)
            accounts._save(db)


def send_one(email: str, user: dict, week: int) -> dict | None:
    made = build(user, _alerts_of(email), week, user.get("unsub", ""))
    if not made or not alerts.send_email(email, made[0], made[1]):
        return None
    return made[2]


def send_due(now: datetime) -> int:
    """Le samedi entre 9 h et 20 h : un envoi par personne et par semaine."""
    if now.weekday() != 5 or not 9 <= now.hour < 20:
        return 0
    week = "{}-{:02d}".format(*now.isocalendar()[:2])
    sent = 0
    for email, user in accounts._load()["users"].items():
        _attempts[:] = [t for t in _attempts if time.time() - t < 86400]
        if len(_attempts) >= MAX_PER_DAY:
            break
        if not user.get("digest") or not user["favs"] or user.get("last_digest") == week:
            continue
        _attempts.append(time.time())
        notes = send_one(email, user, now.isocalendar()[1])
        if notes is not None:
            _set_user(email, last_digest=week, snapshot=notes)
            sent += 1
    return sent


def run_digest():
    while True:
        time.sleep(CHECK_INTERVAL)
        try:
            n = send_due(datetime.now(TZ))
            if n:
                print(f"[Résumé] {n} email(s) envoyé(s)")
        except Exception as e:
            print(f"[Résumé] Erreur : {type(e).__name__}")


class DigestChoice(BaseModel):
    on: bool


@router.post("/api/account/digest")
def choose(req: DigestChoice, request: Request):
    email = accounts._require(request)
    user = accounts._load()["users"].get(email)
    if user is None:
        raise HTTPException(401, "Connectez-vous à votre compte")
    values = {"digest": req.on}
    if req.on:
        values["unsub"] = user.get("unsub") or secrets.token_urlsafe(24)
        values["snapshot"] = user.get("snapshot") or snapshot(user["favs"])
    _set_user(email, **values)
    return {"digest": req.on}


@router.post("/api/account/digest/sample")
def sample(request: Request):
    email = accounts._require(request)
    user = accounts._load()["users"].get(email)
    if not user or not user["favs"]:
        raise HTTPException(400, "Ajoutez d'abord une action à vos favoris")
    now = time.time()
    _samples[:] = [s for s in _samples if now - s[0] < 86400]
    if sum(e == email for _, e in _samples) >= MAX_SAMPLES_PER_DAY or len(_samples) >= 30:
        raise HTTPException(429, "Exemple déjà envoyé, réessayez demain")
    _samples.append((now, email))
    if not user.get("unsub"):
        user["unsub"] = secrets.token_urlsafe(24)
        _set_user(email, unsub=user["unsub"])
    if send_one(email, user, datetime.now(TZ).isocalendar()[1]) is None:
        raise HTTPException(502, "L'email n'a pas pu être préparé, réessayez plus tard")
    return {"success": True}


def _owner(token: str):
    return next((e for e, u in accounts._load()["users"].items()
                 if token and secrets.compare_digest(u.get("unsub", "").encode(), token.encode())), None)


@router.get("/resume/arret")
def stop_page(token: str = ""):
    if not _owner(token):
        return alerts._page("Lien expiré", "Ce résumé n'est plus actif.")
    return alerts._page("Arrêter le résumé", "Vous ne recevrez plus le résumé du samedi.",
                        alerts._button("/resume/arret", token, "Arrêter"))


@router.post("/resume/arret")
def stop(token: str = Form("")):
    email = _owner(token)
    if email:
        _set_user(email, digest=False)
    return alerts._page("C'est fait", "Vous ne recevrez plus le résumé du samedi.")
