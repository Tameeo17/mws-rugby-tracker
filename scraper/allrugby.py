"""Fiche joueur allrugby.com : parcours (avec les clubs de jeunes), formation
(JIFF « formé à … »), poste, âge, nationalité et matchs en sélection saison par
saison."""
from __future__ import annotations

import re
import time
import unicodedata
from datetime import date

import requests
from bs4 import BeautifulSoup

from .common import same_person, same_team

BASE = "https://www.allrugby.com"
HEADERS = {"User-Agent": "Mozilla/5.0 (mws-rugby-tracker; suivi personnel; https://github.com/Tameeo17/mws-rugby-tracker)"}
NOT_SENIOR = re.compile(r"\bA\b|U ?\d{2}|moins de|d[ée]veloppement|barbarian|7|sevens|espoirs|xv\b|emerging|universit", re.I)


def slugs(name: str) -> list[str]:
    """'Ofa Tu'ungafasi' -> ['ofa-tu-ungafasi', 'ofa-tuungafasi']"""
    s = "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c)).lower()
    a = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    b = re.sub(r"[^a-z0-9]+", "-", re.sub(r"['’]", "", s)).strip("-")
    return list(dict.fromkeys([a, b]))


def _get(url: str) -> requests.Response | None:
    for attempt in range(3):
        try:
            r = requests.get(url, headers=HEADERS, timeout=30)
        except requests.RequestException:
            time.sleep(3 * (attempt + 1))
            continue
        if r.status_code in (429, 503):
            time.sleep(10 * (attempt + 1))
            continue
        return r
    return None


def parse(html: str, today: date | None = None) -> dict:
    today = today or date.today()
    soup = BeautifulSoup(html, "html.parser")
    text = re.sub(r"\s+", " ", soup.get_text(" "))
    out: dict = {}

    m = re.search(r"Bio rugbystique (.*?) Nationalit", text)
    bio = m.group(1) if m else ""
    out["bio"] = bio[:400]
    m = re.search(r"âgé de (\d{2}) ans", bio)
    if m:
        out["age"] = int(m.group(1))
    m = re.search(r"au poste de ([^.,]+)", bio)
    if m:
        out["position"] = m.group(1).strip()
    m = re.search(r"formée? en [A-Za-zÀ-ÿ' -]+? à ([^.]+)\.", bio)
    out["trained_at"] = m.group(1).strip() if m else None
    out["jiff"] = None if "JIFF" not in bio else ("NON JIFF" not in bio)
    m = re.search(r"Nationalité sportive ([A-Za-zÀ-ÿ' -]+?) (?:Parcours|Indisponibilit)", text)
    out["nationality"] = m.group(1).strip() if m else None

    clubs = []
    m = re.search(r"Parcours (.*?) (?:Indisponibilit|Positions occup|Ses stats)", text)
    if m:
        for club, y1, y2 in re.findall(r"([^()]+?) \((\d{4}) - (\d{4})\)", m.group(1)):
            end = int(y2)
            clubs.append({"club": club.strip(), "start": int(y1),
                          "end": None if end >= today.year else end,  # fin de contrat future = toujours au club
                          "source": "allrugby"})
    out["clubs"] = clubs

    # tableau « Statistiques générales » : saison / club / compétition / matchs
    caps = 0
    seasons_with_nat = set()
    tbl = next((t for t in soup.find_all("table")
                if "Saison" in t.get_text() and "Compétition" in t.get_text() and "V/N/D" in t.get_text()), None)
    nat = (out.get("nationality") or "").lower()
    if tbl:
        season, club = None, None
        for tr in tbl.find_all("tr")[1:]:
            cells = [re.sub(r"\s+", " ", c.get_text(" ") or " ".join(i.get("alt", "") or i.get("title", "") for i in c.find_all("img"))).strip()
                     for c in tr.find_all(["td", "th"])]
            if len(cells) < 11:
                continue
            if len(cells) >= 14 and cells[-14]:
                season = cells[-14]
            if len(cells) >= 12:  # nouvelle ligne de club : un club illisible ne doit pas hériter du précédent
                club = cells[-12] or None
            try:
                n = int(cells[-10])
            except ValueError:
                continue
            c = (club or "").strip()
            is_nat = bool(c) and not NOT_SENIOR.search(c) and (
                (nat and (c.lower() in nat or nat in c.lower())) or c.lower() in NATIONAL_TEAMS)
            if is_nat and n <= 15:  # plus de 15 tests dans une saison : ligne mal lue, ignorée
                caps += n
                seasons_with_nat.add(season)
    out["caps"] = caps if tbl else None
    out["caps_seasons"] = len(seasons_with_nat)
    return out


NATIONAL_TEAMS = {
    "france", "angleterre", "galles", "pays de galles", "ecosse", "écosse", "irlande", "italie", "argentine",
    "afrique du sud", "nouvelle-zélande", "nouvelle zelande", "australie", "fidji", "samoa", "tonga", "japon",
    "géorgie", "georgie", "roumanie", "portugal", "espagne", "uruguay", "chili", "canada", "etats-unis", "usa",
    "lions britanniques", "british and irish lions",
}


def lookup(name: str, team: str | None) -> dict:
    """Cherche la fiche du joueur ; vérifie que le club du maillot figure dans son parcours."""
    for slug in slugs(name):
        r = _get(f"{BASE}/joueurs/{slug}")
        time.sleep(1)  # politesse envers le site
        if not r or r.status_code != 200 or "/joueurs/" not in r.url:
            continue
        title = BeautifulSoup(r.text[:5000], "html.parser").title
        title = title.get_text() if title else ""
        if not same_person(title.split(":")[0].title(), name):
            continue
        data = parse(r.text)
        if team and data["clubs"] and not any(same_team(c["club"], team) for c in data["clubs"]):
            continue  # homonyme probable
        data["url"] = r.url
        return data
    return {}
