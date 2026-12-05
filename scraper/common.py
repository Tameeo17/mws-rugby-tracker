"""Outils partagés : stockage JSON, normalisation des noms, dates."""
from __future__ import annotations

import json
import os
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("MWS_DATA_DIR", ROOT / "data"))


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def load(name: str, default):
    p = DATA / name
    if not p.exists():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return default


def save(name: str, obj) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = DATA / (name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(DATA / name)


def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def norm(s: str) -> str:
    """Nom normalisé : minuscules, sans accents ni ponctuation."""
    s = strip_accents(s or "").lower()
    s = re.sub(r"[^a-z0-9 ]+", " ", s.replace("'", "").replace("’", ""))
    return re.sub(r"\s+", " ", s).strip()


def player_id(name: str) -> str:
    return norm(name).replace(" ", "-")


def parse_price(txt: str) -> float | None:
    """'1 416 €' -> 1416.0 ; '£1,234' -> 1234.0"""
    if not txt:
        return None
    t = txt.replace(" ", " ").replace("\xa0", " ")
    m = re.search(r"(\d[\d ,.]*)", t)
    if not m:
        return None
    raw = m.group(1).strip().replace(" ", "")
    # 1,234.56 / 1.234,56 / 1234
    if "," in raw and "." in raw:
        raw = raw.replace(",", "") if raw.rfind(".") > raw.rfind(",") else raw.replace(".", "").replace(",", ".")
    elif "," in raw:
        parts = raw.split(",")
        raw = raw.replace(",", "") if len(parts[-1]) == 3 else raw.replace(",", ".")
    elif raw.count(".") >= 1 and len(raw.split(".")[-1]) == 3:
        raw = raw.replace(".", "")
    try:
        return float(raw)
    except ValueError:
        return None


# Équipes MWS -> nom utilisé par ESPN (complété automatiquement par correspondance floue)
TEAM_ALIASES = {
    "asm clermont auvergne": "clermont auvergne",
    "rc toulonnais": "toulon",
    "rc toulon": "toulon",
    "stade rochelais": "la rochelle",
    "union bordeaux begles": "bordeaux begles",
    "section paloise": "pau",
    "usa perpignan": "perpignan",
    "lyon ou": "lyon",
    "aviron bayonnais": "bayonne",
    "castres olympique": "castres",
    "montpellier herault rugby": "montpellier",
    "stade toulousain": "toulouse",
    "stade francais": "stade francais",
    "stade francais paris": "stade francais",
    "racing 92": "racing 92",
    "us montauban": "montauban",
    "rc vannes": "vannes",
    "valence romans drome rugby": "valence romans",
    "bath rugby": "bath",
    "bath": "bath",
    "gloucester rugby": "gloucester",
    "bristol bears": "bristol",
    "leicester tigers": "leicester",
    "northampton saints": "northampton",
    "northampton": "northampton",
    "sale sharks": "sale",
    "saracens": "saracens",
    "exeter chiefs": "exeter",
    "newcastle red bulls": "newcastle",
    "newcastle falcons": "newcastle",
    "harlequins": "harlequins",
    "ospreys": "ospreys",
    "dragons": "dragons",
    "fijian drua": "fijian drua",
    "queensland reds": "reds",
    "blues": "blues",
    "hurricanes": "hurricanes",
    "france rugby": "france",
    "south african rugby": "south africa",
    "the british irish lions": "british and irish lions",
    "scottish rugby": "scotland",
    "argentina rugby": "argentina",
}

GENERIC_TEAM_WORDS = {"rugby", "rc", "us", "fc", "club", "the", "union", "asm", "usa", "ou", "olympique", "section"}


def team_key(name: str) -> str:
    n = norm(name)
    return TEAM_ALIASES.get(n, n)


def team_tokens(name: str) -> set[str]:
    return {t for t in team_key(name).split() if t not in GENERIC_TEAM_WORDS}


def same_team(a: str, b: str) -> bool:
    ka, kb = team_key(a), team_key(b)
    if ka == kb or ka in kb or kb in ka:
        return True
    ta, tb = team_tokens(a), team_tokens(b)
    return bool(ta and tb and (ta <= tb or tb <= ta))


def same_person(a: str, b: str) -> bool:
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    pa, pb = na.split(), nb.split()
    # même nom de famille (dernier mot ou derniers mots) + même initiale de prénom
    if pa[-1] == pb[-1] and pa[0][0] == pb[0][0]:
        return True
    return na.replace(" ", "") == nb.replace(" ", "")
