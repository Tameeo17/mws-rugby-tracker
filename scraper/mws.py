"""Collecte MatchWornShirt (rugby) avec un navigateur sans écran (Playwright).

Les pages MWS chargent les produits et les prix en JavaScript : on les ouvre
comme un visiteur et on lit ce qui s'affiche.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from .common import now_iso, parse_price, player_id

BASE = "https://mws.com"
RUGBY = BASE + "/fr/category/rugby"

BADGES = {"Porté", "Préparé", "Signé", "Utilisé en match"}
NOT_A_PLAYER = re.compile(
    r"squad|signed|shirt|ball|ballon|places?|vip|staff|framed|encadr|limited|edition|ticket|hospitality|boots?|team",
    re.I,
)
EUR = "€"


def _slug(href: str) -> str:
    return href.split("?")[0].rstrip("/").split("/")[-1]


def accept_cookies(page) -> None:
    """Refuse les cookies non essentiels si la bannière apparaît."""
    for label in ("Refuser", "Tout refuser", "Continuer sans accepter", "Reject all", "Decline"):
        try:
            btn = page.get_by_role("button", name=re.compile(label, re.I))
            if btn.count():
                btn.first.click(timeout=2000)
                return
        except Exception:
            pass


def goto(page, url: str) -> None:
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    accept_cookies(page)


def event_links(page) -> list[str]:
    hrefs = page.eval_on_selector_all(
        'main a[href*="/event/"]', "els => els.map(a => a.getAttribute('href'))"
    )
    out = []
    for h in hrefs:
        s = _slug(h or "")
        if s and s not in out:
            out.append(s)
    return out


def discover(page, known: set[str], max_clicks: int = 60) -> tuple[list[str], list[str]]:
    """Renvoie (événements en cours, événements passés) visibles depuis la page rugby.

    Les ventes passées se chargent par 8 via « Afficher plus d'articles » ; on
    s'arrête dès qu'un clic n'apporte plus que des événements déjà connus.
    """
    goto(page, RUGBY)
    live = event_links(page)
    btn = page.locator("main button", has_text=re.compile("enchères passées", re.I))
    if btn.count():
        btn.first.click()
        page.wait_for_timeout(2500)
    seen = event_links(page)
    stale_clicks = 0
    for _ in range(max_clicks):
        more = page.locator("main button, main a", has_text=re.compile(r"^\s*Afficher plus d'articles\s*$", re.I))
        if not more.count():
            break
        before = set(seen)
        more.first.click()
        page.wait_for_timeout(2500)
        seen = event_links(page)
        new = [s for s in seen if s not in before]
        if not new:
            break
        if all(s in known for s in new):
            stale_clicks += 1
            if stale_clicks >= 2:  # deux paquets déjà connus : le reste l'est aussi
                break
        else:
            stale_clicks = 0
    past = [s for s in seen if s not in live]
    return live, past


def match_date_from_slug(slug: str) -> str | None:
    m = re.match(r"(\d{2})-(\d{2})-(\d{4})-", slug)
    if not m:
        return None
    d, mth, y = m.groups()
    return f"{y}-{mth}-{d}"


def parse_remaining(txt: str) -> timedelta | None:
    """'4j 7h', '3 jours restants', '5h 12min', '1 jour restant'"""
    t = txt.lower()
    days = re.search(r"(\d+)\s*(?:j\b|jour)", t)
    hours = re.search(r"(\d+)\s*h", t)
    mins = re.search(r"(\d+)\s*min", t)
    if not (days or hours or mins):
        return None
    return timedelta(
        days=int(days.group(1)) if days else 0,
        hours=int(hours.group(1)) if hours else 0,
        minutes=int(mins.group(1)) if mins else 0,
    )


def parse_card(text: str) -> dict:
    """Texte d'une carte produit -> champs.

    Exemple : 'Porté\\nSigné\\nCiaran Donoghue\\nEnchère gagnante\\n574 €\\nTerminée'
    """
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    badges = [l for l in lines if l in BADGES]
    rest = [l for l in lines if l not in BADGES]
    name = rest[0] if rest else ""
    price_line = next((l for l in rest if EUR in l), "")
    label = next((l for l in rest if l.lower().startswith("enchère") or l.lower().startswith("prix")), "")
    status = rest[-1] if rest else ""
    return {
        "name": name,
        "worn": "Porté" in badges,
        "prepared": "Préparé" in badges,
        "signed": "Signé" in badges,
        "price": parse_price(price_line),
        "label": label,
        "status_text": status,
        "ended": status.lower().startswith("termin") or "gagnante" in label.lower(),
    }


def is_player_item(card: dict) -> bool:
    return bool(card["name"]) and card["worn"] and card["signed"] and not NOT_A_PLAYER.search(card["name"])


def scrape_event(page, slug: str) -> dict:
    """Lit une page d'événement : titre, équipe, statut, date de fin, produits."""
    goto(page, f"{BASE}/fr/event/{slug}")
    # fait défiler jusqu'à ce que le nombre de cartes ne bouge plus
    last = -1
    for _ in range(15):
        n = page.locator('main a[href*="/product/"]').count()
        if n == last:
            break
        last = n
        page.mouse.wheel(0, 4000)
        page.wait_for_timeout(1200)

    body = page.inner_text("main")
    title = slug
    m = re.search(r"\n([^\n]+ - [^\n]+)\n", "\n" + body)
    if m:
        title = m.group(1).strip()
    owner = None
    m = re.search(r"Toutes les enchères pour ([^\n]+)", body)
    if m:
        owner = m.group(1).strip()

    ended_at = None
    m = re.search(r"TERMIN[ÉE] LE\s*\n?\s*(\d{2})/(\d{2})/(\d{4})\s+(\d{2}):(\d{2})", body, re.I)
    if m:
        d, mo, y, h, mi = map(int, m.groups())
        # heure affichée en heure de Paris ; on stocke telle quelle avec le fuseau +01:00 approximatif
        ended_at = datetime(y, mo, d, h, mi, tzinfo=timezone(timedelta(hours=1))).isoformat()
    remaining = None
    m = re.search(r"TEMPS RESTANT\s*\n\s*([^\n]+)", body, re.I)
    if m:
        remaining = parse_remaining(m.group(1))

    cards = page.eval_on_selector_all(
        'main a[href*="/product/"]',
        """els => els.map(a => {
            const imgs = [...a.querySelectorAll('img')].map(i => i.currentSrc || i.src || i.getAttribute('data-src') || '');
            const img = imgs.find(u => /shirt_back/.test(u)) || imgs.find(u => /imgix|products/.test(u)) || '';
            return {href: a.getAttribute('href'), text: a.innerText, img};
        })""",
    )
    products, seen = [], set()
    for c in cards:
        pid = _slug(c["href"] or "")
        if not pid or pid in seen:
            continue
        seen.add(pid)
        card = parse_card(c["text"] or "")
        card["id"] = pid
        if c.get("img"):
            card["image"] = c["img"].split("?")[0]  # photo du maillot (sans les paramètres de taille)
        products.append(card)
    end_estimate = None
    if remaining is not None:
        end_estimate = (datetime.now(timezone.utc) + remaining).replace(second=0, microsecond=0).isoformat()

    teams = [t.strip() for t in title.split(" - ", 1)] if " - " in title else [title]
    return {
        "slug": slug,
        "url": f"{BASE}/fr/event/{slug}",
        "title": title,
        "teams": teams,
        "owner_team": owner,
        "match_date": match_date_from_slug(slug),
        "ended_at": ended_at,
        "end_estimate": end_estimate,
        "status": "ended" if ended_at else "live",
        "scraped_at": now_iso(),
        "products": products,
    }


def scrape_product(page, pid: str) -> dict:
    """Taille et numéro de maillot (page produit)."""
    goto(page, f"{BASE}/fr/product/{pid}")
    body = page.inner_text("main")
    out = {}
    m = re.search(r"NUMÉRO DU MAILLOT\s*\n\s*(\d{1,2})\b", body, re.I)
    if m:
        out["jersey_number"] = int(m.group(1))
    m = re.search(r"\bTAILLE\s*\n\s*([A-Z0-9]{1,5})\b", body)
    if m:
        out["size"] = m.group(1)
    return out


def merge_event(ev: dict, events: dict, sales: dict) -> int:
    """Intègre un événement scrappé dans events/sales. Renvoie le nb de maillots joueurs."""
    products = ev.pop("products")
    prev = events.get(ev["slug"], {})
    prev.update({k: v for k, v in ev.items() if v is not None})
    events[ev["slug"]] = prev
    n = 0
    ts = ev["scraped_at"]
    for p in products:
        if not is_player_item(p):
            continue
        s = sales.get(p["id"])
        if s and s.get("event") != ev["slug"]:
            continue  # carte « vus récemment » d'un autre événement
        if s is None:
            s = sales[p["id"]] = {
                "id": p["id"],
                "url": f"{BASE}/fr/product/{p['id']}",
                "event": ev["slug"],
                "player": p["name"],
                "player_id": player_id(p["name"]),
                "team": ev.get("owner_team") or (ev["teams"][0] if ev["teams"] else None),
                "match_date": ev.get("match_date"),
                "snapshots": [],
            }
        s["prepared"] = p["prepared"]
        if p.get("image"):
            s["image"] = p["image"]
        s.setdefault("image", None)  # None = cherchée mais absente (évite de relire l'événement à chaque passage)
        s["price"] = p["price"]
        ended = p["ended"] or ev["status"] == "ended"
        s["status"] = "ended" if ended else "live"
        if ended:
            s["ended_at"] = ev.get("ended_at") or s.get("ended_at")
            if s["snapshots"] and p["price"] is not None and s["snapshots"][-1][1] != p["price"]:
                s["snapshots"].append([s["ended_at"] or ts, p["price"]])
        else:
            s["end_estimate"] = ev.get("end_estimate")
            if p["price"] is not None and (not s["snapshots"] or s["snapshots"][-1][1] != p["price"]):
                s["snapshots"].append([ts, p["price"]])
        n += 1
    return n
