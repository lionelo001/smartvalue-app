"""
Une page par entreprise (pour Google), la liste des entreprises et le plan du site.
"""
from __future__ import annotations
import html
from urllib.parse import quote

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, Response

SITE = "https://www.smartvaluescanner.com"
router = APIRouter()
esc = html.escape


def _rows() -> list:
    from main import _cache
    # une même valeur peut figurer dans deux secteurs : une seule ligne par code
    seen = {}
    for r in _cache.get("results", []):
        seen.setdefault(r["Ticker"], r)
    return list(seen.values())


def _verdict(score: float) -> str:
    return "Très solide" if score >= 75 else "Solide" if score >= 60 else "Correct" if score >= 40 else "Fragile"


def _name(r: dict) -> str:
    name = r.get("Société") or r["Ticker"]
    if name.endswith(("…", "...")):
        name = name.rstrip(".…").rsplit(" ", 1)[0]
    return name


def _num(value: float, digits: int = 2) -> str:
    return f"{value:,.{digits}f}".replace(",", "\u202f").replace(".", ",")


def _points(r: dict) -> tuple[list, list]:
    """Points forts et points à surveiller, tirés uniquement des chiffres disponibles."""
    roe, margin, debt, per = r.get("ROE %"), r.get("Marge %"), r.get("Dette/Equity"), r.get("PER")
    growth, div = r.get("Croissance CA %") or 0, r.get("Div %") or 0
    good, watch = [], []
    if roe and roe >= 15:
        good.append(("Très rentable", "Elle gagne beaucoup par rapport à l'argent des actionnaires."))
    if margin and margin >= 15:
        good.append(("Bonne marge", f"Il lui reste environ {_num(margin, 0)} € de bénéfice pour 100 € de ventes."))
    if debt and 0 < debt < 0.6:
        good.append(("Peu endettée", "Ses dettes restent faibles par rapport à ses fonds propres."))
    if per and 1 < per < 18:
        good.append(("Prix raisonnable", f"L'action vaut environ {_num(per, 0)} fois le bénéfice annuel par action."))
    if growth >= 10:
        good.append(("Ventes en forte hausse", f"Environ +{_num(growth, 0)} % sur un an."))
    if div >= 2:
        good.append(("Verse un dividende", f"Environ {_num(div, 1)} % par an au cours actuel."))
    if debt and debt > 1.5:
        watch.append(("Assez endettée", "Ses dettes sont élevées par rapport à ses fonds propres."))
    if per and per > 30:
        watch.append(("Prix élevé", f"L'action vaut environ {_num(per, 0)} fois le bénéfice annuel par action."))
    if growth < 0:
        watch.append(("Ventes en recul", f"Environ {_num(growth, 0)} % sur un an."))
    if margin and margin < 5:
        watch.append(("Marge faible", "Il lui reste peu de bénéfice sur ses ventes."))
    return good[:4], watch[:3]


STYLE = """*{box-sizing:border-box;margin:0;padding:0}
body{background:#0F1117;color:#F1F5F9;font-family:-apple-system,Segoe UI,Roboto,sans-serif;line-height:1.55;overflow-wrap:anywhere}
main{max-width:560px;margin:0 auto;padding:20px 20px 40px}
a{color:#93C5FD}.brand{font-weight:800;text-decoration:none}
h1{font-size:1.5rem;line-height:1.25;margin:16px 0}h2{font-size:1.05rem;margin:24px 0 8px}
.box{background:#1A1D27;border-radius:14px;padding:14px 16px;display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap}
.label,.muted{color:#B0B8CC;font-size:.85rem}.big{font-size:1.3rem;font-weight:700}.good{color:#4ADE80}
ul{list-style:none}li{padding:10px 0;border-bottom:1px solid #2E3348}li b{display:block}
.btn{display:block;text-align:center;padding:14px;border-radius:12px;background:#2563EB;color:#fff;font-weight:700;text-decoration:none;margin-top:20px}
.note{margin-top:24px;font-size:.8rem;color:#8892A8}"""


def _page(title: str, description: str, path: str, body: str, status: int = 200) -> HTMLResponse:
    url = SITE + path
    return HTMLResponse(status_code=status, content=(
        '<!doctype html><html lang="fr"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{esc(title)}</title><meta name="description" content="{esc(description)}">'
        f'<link rel="canonical" href="{esc(url)}"><meta property="og:title" content="{esc(title)}">'
        f'<meta property="og:description" content="{esc(description)}"><meta property="og:url" content="{esc(url)}">'
        f'<meta property="og:image" content="{SITE}/preview.png?v=2"><style>{STYLE}</style>'
        '<script src="/static/consent.js?v=1"></script></head><body><main>'
        f'<a class="brand" href="/app">SmartValue</a>{body}'
        '<p class="note">Notes calculées automatiquement à partir de données publiques, qui peuvent être incomplètes '
        'ou en retard. Information générale, pas un conseil en investissement. '
        '<a href="/confidentialite">Confidentialité</a></p></main></body></html>'))


def _link(r: dict) -> str:
    return f'/action/{quote(r["Ticker"])}'


@router.get("/action/{ticker}")
def company(ticker: str):
    rows = _rows()
    r = next((x for x in rows if x["Ticker"].upper() == ticker.upper()), None)
    if not r:
        return _page("Entreprise introuvable | SmartValue", "Cette page n'existe pas.", "/actions",
                     '<h1>Entreprise introuvable</h1><a class="btn" href="/actions">Voir toutes les entreprises</a>', 404)
    name, score = _name(r), r.get("Score") or 0
    verdict = _verdict(score)
    symbol = {"USD": "$", "EUR": "€", "GBP": "£"}.get(r.get("Devise"), r.get("Devise") or "")
    price = f'{_num(r["Prix"])}&nbsp;{esc(symbol)}' if r.get("Prix") else "—"
    good, watch = _points(r)

    def items(points, icon):
        return "<ul>" + "".join(f"<li><b>{icon} {t}</b><span class=\"muted\">{d}</span></li>" for t, d in points) + "</ul>"

    same = [x for x in rows if x.get("Secteur") == r.get("Secteur") and x["Ticker"] != r["Ticker"]][:5]
    body = (f'<h1>Action {esc(name)} : l\'entreprise est-elle solide ?</h1>'
            f'<div class="box"><div><div class="label">Note SmartValue</div><div class="big{" good" if score >= 60 else ""}">{verdict}</div></div>'
            f'<div><div class="label">Cours</div><div class="big">{price}</div></div></div>'
            f'<p class="muted" style="margin-top:10px">{esc(r["Ticker"])} · {esc(r.get("Secteur") or "")}</p>'
            + (f'<h2>Points forts</h2>{items(good, "✅")}' if good else "")
            + (f'<h2>À surveiller</h2>{items(watch, "⚠️")}' if watch else "")
            + f'<a class="btn" href="/app?q={quote(r["Ticker"])}">Voir l\'analyse complète et suivre</a>'
            + (('<h2>Dans le même secteur</h2><ul>' + "".join(
                f'<li><a href="{_link(x)}">{esc(_name(x))}</a> <span class="muted">{_verdict(x.get("Score") or 0)}</span></li>'
                for x in same) + "</ul>") if same else "")
            + '<p style="margin-top:16px"><a href="/actions">Toutes les entreprises notées</a></p>')
    return _page(f"Action {name} ({r['Ticker']}) : analyse et note | SmartValue",
                 f"{name} est-elle une entreprise solide ? Note SmartValue : {verdict}. Rentabilité, dettes et prix expliqués simplement.",
                 _link(r), body)


@router.get("/actions")
def companies():
    rows = sorted(_rows(), key=lambda x: _name(x).lower())
    body = (f'<h1>{len(rows)} entreprises notées</h1><ul>' + "".join(
        f'<li><a href="{_link(r)}">{esc(_name(r))}</a> <span class="muted">{_verdict(r.get("Score") or 0)} · {esc(r.get("Secteur") or "")}</span></li>'
        for r in rows) + '</ul>')
    return _page("Toutes les actions analysées | SmartValue",
                 "La liste des entreprises notées par SmartValue : solidité expliquée simplement, en français.", "/actions", body)


@router.get("/sitemap.xml")
def sitemap():
    paths = ["/", "/app", "/actions"] + [_link(r) for r in _rows()]
    content = ('<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
               + "".join(f"<url><loc>{esc(SITE + p)}</loc><changefreq>daily</changefreq></url>" for p in paths)
               + "</urlset>")
    return Response(content=content, media_type="application/xml")
