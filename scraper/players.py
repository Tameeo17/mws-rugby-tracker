"""Fiches joueurs : croisement Wikipedia (en + fr), Wikidata et RugbyPass.

Champs consolidés :
  caps            sélections internationales (équipe nationale senior)
  honours         nombre de titres listés (section Honours / Palmarès)
  clubs           parcours [{club, start, end, apps, source}]
  years_at_club   années passées dans le club du maillot (toutes périodes cumulées)
  trained_at_club formé au club (club de jeunes = club du maillot)
  captain_text    le joueur est décrit comme capitaine dans une source texte
"""
from __future__ import annotations

import re
import time
from datetime import date

import requests

from . import allrugby
from .common import norm, now_iso, same_person, same_team

# Wikimedia exige un User-Agent identifiable avec un moyen de contact
UA = {"User-Agent": "mws-rugby-tracker/1.1 (https://github.com/Tameeo17/mws-rugby-tracker; suivi personnel) python-requests"}
NOT_SENIOR = re.compile(r"\bu ?\d{2}\b|under|sevens|\b7s\b|\bxv\b|barbarian|emerging|\ba\b$|students|universit|schools|jeunes|espoirs|-20|moins de", re.I)


class SourceError(Exception):
    """La source n'a pas répondu (blocage, quota) : à distinguer de « joueur absent »."""


def _get_json(url: str, params: dict | None = None) -> dict:
    last = None
    for attempt in range(4):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=30)
        except requests.RequestException as e:
            last = e
            time.sleep(2 * (attempt + 1))
            continue
        if r.status_code in (403, 429, 503):
            last = f"HTTP {r.status_code}"
            time.sleep(int(r.headers.get("Retry-After", 0) or 0) or 5 * (attempt + 1))
            continue
        r.raise_for_status()
        time.sleep(0.2)
        return r.json()
    raise SourceError(f"{url}: {last}")


def _api(lang: str, params: dict) -> dict:
    return _get_json(f"https://{lang}.wikipedia.org/w/api.php", {"format": "json", "formatversion": 2, **params})


def clean(v: str) -> str:
    v = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", "", v, flags=re.S)
    v = re.sub(r"<[^>]+>", " ", v)
    v = re.sub(r"\{\{(?:nowrap|small|nobr)\|([^{}]*)\}\}", r"\1", v, flags=re.I)
    v = re.sub(r"\{\{[^{}]*\}\}", "", v)
    v = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", v)
    v = v.replace("'''", "").replace("''", "").replace("&nbsp;", " ")
    return re.sub(r"\s+", " ", v).strip()


def infobox_params(wikitext: str) -> dict[str, str]:
    m = re.search(r"\{\{\s*Infobox", wikitext, re.I)
    if not m:
        return {}
    # extrait le modèle en équilibrant les accolades
    i, depth = m.start(), 0
    j = i
    while j < len(wikitext):
        if wikitext.startswith("{{", j):
            depth += 1
            j += 2
            continue
        if wikitext.startswith("}}", j):
            depth -= 1
            j += 2
            if depth == 0:
                break
            continue
        j += 1
    box = wikitext[i:j]
    params, buf, depth = {}, "", 0
    parts = []
    k = 2
    while k < len(box) - 2:
        ch2 = box[k:k + 2]
        if ch2 in ("{{", "[["):
            depth += 1
            buf += ch2
            k += 2
            continue
        if ch2 in ("}}", "]]"):
            depth -= 1
            buf += ch2
            k += 2
            continue
        if box[k] == "|" and depth == 0:
            parts.append(buf)
            buf = ""
        else:
            buf += box[k]
        k += 1
    parts.append(buf)
    for p in parts[1:]:
        if "=" in p:
            key, val = p.split("=", 1)
            params[key.strip().lower()] = val.strip()
    return params


def parse_years(v: str) -> tuple[int | None, int | None, bool]:
    """'2014–2022' -> (2014, 2022, False) ; '2019–' -> (2019, None, True)"""
    v = clean(v)
    ys = [int(y) for y in re.findall(r"(?:19|20)\d{2}", v)]
    if not ys:
        return None, None, False
    ongoing = bool(re.search(r"[–—-]\s*$|present|présent|aujourd", v, re.I)) or len(ys) == 1 and re.search(r"[–—-]", v)
    if len(ys) == 1:
        return ys[0], (None if ongoing else ys[0]), bool(ongoing)
    return ys[0], ys[-1], False


def to_int(v: str | None) -> int | None:
    if not v:
        return None
    m = re.search(r"\d+", clean(v))
    return int(m.group()) if m else None


def numbered(params: dict, prefixes: tuple[str, ...]) -> dict[int, str]:
    out = {}
    for k, v in params.items():
        for pre in prefixes:
            m = re.fullmatch(re.escape(pre) + r"\s*(\d+)", k)
            if m:
                out[int(m.group(1))] = v
    return out


def parse_en(wikitext: str) -> dict:
    p = infobox_params(wikitext)
    clubs = []
    yrs, cls, apps = numbered(p, ("years",)), numbered(p, ("clubs", "club")), numbered(p, ("apps", "caps"))
    for i in sorted(cls):
        s, e, _ = parse_years(yrs.get(i, ""))
        clubs.append({"club": clean(cls[i]), "start": s, "end": e, "apps": to_int(apps.get(i)), "source": "wikipedia-en"})
    youth = [clean(v) for _, v in sorted(numbered(p, ("youthclubs", "youthclub", "youth_clubs")).items())]
    caps = 0
    found = False
    nt, nc = numbered(p, ("nationalteam", "rep_team")), numbered(p, ("nationalcaps", "nationalapps", "rep_caps"))
    for i, team in nt.items():
        if NOT_SENIOR.search(clean(team)):
            continue
        c = to_int(nc.get(i))
        if c is not None:
            caps += c
            found = True
    return {
        "clubs": clubs,
        "youth": youth,
        "caps": caps if found else None,
        "national_team": next((clean(t) for t in nt.values() if not NOT_SENIOR.search(clean(t))), None),
        "honours": count_section_items(wikitext, ("honours", "honors", "achievements")),
        "captain_text": mentions_captain(wikitext, (r"captained", r"captaincy", r"(?:club|team|named|appointed as|was|is the|co-|vice-) ?captain")),
        "trained_text": bool(re.search(r"(came|graduated|progressed) through (the|their) [^.]{0,40}academy", wikitext, re.I)),
    }


def parse_fr(wikitext: str) -> dict:
    p = infobox_params(wikitext)
    clubs = []
    yrs = numbered(p, ("années", "annees", "saison", "saisons", "période", "periode", "années club", "année"))
    cls = numbered(p, ("club", "clubs", "équipe", "equipe"))
    mts = numbered(p, ("matchs", "matches", "matchs club", "sélections club"))
    for i in sorted(cls):
        s, e, _ = parse_years(yrs.get(i, ""))
        clubs.append({"club": clean(cls[i]), "start": s, "end": e, "apps": to_int(mts.get(i)), "source": "wikipedia-fr"})
    # sélections : plus grande valeur parmi les champs « sélection nationale »
    caps = None
    for k, v in p.items():
        if re.search(r"(sélection|selection|nationa).*(match|sélection|selection|cape)|^sélections?\s*\d*$|matchs? (en )?sélection", k):
            n = to_int(v)
            if n is not None and n < 200:
                caps = max(caps or 0, n)
    youth = [clean(v) for k, v in p.items() if re.search(r"jeune|junior|formation", k)]
    return {
        "clubs": clubs,
        "youth": youth,
        "caps": caps,
        "honours": count_section_items(wikitext, ("palmarès", "palmares")),
        "captain_text": mentions_captain(wikitext, (r"capitanat", r"capitaine (?:du|de l[a'’]|de la|des)", r"(?:nommé|désigné|élu) capitaine")),
        "trained_text": bool(re.search(r"formé (au|à l[a'’]|à|par le)", wikitext, re.I)),
        "trained_where": re.findall(r"formé (?:au|à l[a'’]|à|par le) ?\[?\[?([^\]|.,\n]{2,40})", wikitext, re.I)[:3],
    }


def count_section_items(wikitext: str, names: tuple[str, ...]) -> int | None:
    pat = r"^==+\s*(?:" + "|".join(re.escape(n) for n in names) + r")[^=]*==+\s*$"
    m = re.search(pat, wikitext, re.I | re.M)
    if not m:
        return None
    rest = wikitext[m.end():]
    nxt = re.search(r"^==[^=].*==\s*$", rest, re.M)
    sect = rest[: nxt.start()] if nxt else rest
    items = [l for l in sect.splitlines() if re.match(r"^\*+\s*\S", l)]
    # on ne compte que les lignes qui ressemblent à un titre (année ou mot-clé)
    titles = [l for l in items if re.search(r"(19|20)\d{2}|winner|champion|vainqueur|titre|cup|coupe|trophy|grand slam|tournoi", l, re.I)]
    return len(titles)


def mentions_captain(wikitext: str, words: tuple[str, ...]) -> bool:
    body = re.sub(r"\{\{[^{}]*\}\}", "", wikitext)
    return any(re.search(r"\b" + w, body, re.I) for w in words)


def wiki_lookup(lang: str, name: str) -> tuple[str | None, str | None, str | None]:
    """Renvoie (titre, wikitexte, qid) de la page du joueur, ou (None, None, None)."""
    q = _api(lang, {"action": "query", "list": "search", "srsearch": f'"{name}" rugby', "srlimit": 5})
    for hit in q.get("query", {}).get("search", []):
        title = hit["title"]
        base = re.sub(r"\s*\(.*\)$", "", title)
        if not same_person(base, name):
            continue
        r = _api(lang, {"action": "query", "prop": "revisions|pageprops", "rvprop": "content",
                        "rvslots": "main", "titles": title, "redirects": 1})
        try:
            page = r["query"]["pages"][0]
            text = page["revisions"][0]["slots"]["main"]["content"]
        except (KeyError, IndexError):
            continue
        if not re.search(r"rugby", text, re.I):
            continue
        return page["title"], text, page.get("pageprops", {}).get("wikibase_item")
    return None, None, None


def wikidata(qid: str) -> dict:
    """Parcours club (P54) avec dates et nombre de matchs (P1350)."""
    out = {"clubs": [], "caps": None}
    e = _get_json(f"https://www.wikidata.org/wiki/Special:EntityData/{qid}.json")
    try:
        claims = e["entities"][qid]["claims"].get("P54", [])
    except KeyError:
        return out
    rows, ids = [], []
    for c in claims:
        try:
            tid = c["mainsnak"]["datavalue"]["value"]["id"]
        except KeyError:
            continue
        q = c.get("qualifiers", {})

        def year(pid):
            try:
                return int(q[pid][0]["datavalue"]["value"]["time"][1:5])
            except (KeyError, ValueError, IndexError):
                return None

        def amount(pid):
            try:
                return int(float(q[pid][0]["datavalue"]["value"]["amount"]))
            except (KeyError, ValueError, IndexError):
                return None

        rows.append((tid, year("P580"), year("P582"), amount("P1350")))
        ids.append(tid)
    labels = {}
    for i in range(0, len(ids), 50):
        try:
            r = _get_json("https://www.wikidata.org/w/api.php", {
                "action": "wbgetentities", "ids": "|".join(ids[i:i + 50]), "props": "labels",
                "languages": "en|fr", "format": "json"})
            for k, v in r.get("entities", {}).items():
                lab = v.get("labels", {})
                labels[k] = (lab.get("en") or lab.get("fr") or {}).get("value", k)
        except Exception:
            pass
    caps = None
    for tid, s, e_, n in rows:
        label = labels.get(tid, tid)
        if re.search(r"national rugby union team|équipe .* de rugby à XV", label, re.I) and not NOT_SENIOR.search(label):
            if n is not None:
                caps = (caps or 0) + n
            continue
        out["clubs"].append({"club": label, "start": s, "end": e_, "apps": n, "source": "wikidata"})
    out["caps"] = caps
    return out


def rugbypass(page, name: str) -> dict:
    """Page joueur RugbyPass (rendue par le navigateur) : équipes et biographie."""
    slug = norm(name).replace(" ", "-")
    url = f"https://www.rugbypass.com/players/{slug}/"
    try:
        resp = page.goto(url, wait_until="domcontentloaded", timeout=45000)
        if resp and resp.status >= 400:
            return {}
        page.wait_for_timeout(2500)
        page.mouse.wheel(0, 6000)
        page.wait_for_timeout(1500)
        text = page.inner_text("body")
    except Exception:
        return {}
    if "404" in (page.title() or ""):
        return {}
    out = {"url": url}
    m = re.search(re.escape(name) + r"\s+Teams\s*\n(.*?)\n\s*(?:France|FR|RugbyPass|Home)\s*\n\s*(?:FR|Fixtures|Home)", text, re.S | re.I)
    teams_block = m.group(1) if m else ""
    out["teams"] = [t.strip() for t in teams_block.split("\n") if t.strip() and t.strip() != "View Team"]
    m = re.search(re.escape(name) + r"\s+Bio\s*\n(.*?)\n\s*" + re.escape(name) + r"\s+Teams", text, re.S | re.I)
    bio = m.group(1).strip() if m else ""
    out["captain_text"] = bool(re.search(r"\bcaptain", bio, re.I))
    out["bio_excerpt"] = bio[:400]
    m = re.search(r"Nationality\s*\n?\s*Age\s*\n?\s*(\d{2})", text)
    if m:
        out["age"] = int(m.group(1))
    return out


def club_spells(clubs: list[dict], team: str) -> list[dict]:
    return [c for c in clubs if c.get("club") and c.get("start") and same_team(c["club"], team)]


def years_at(clubs: list[dict], team: str, today: date | None = None) -> tuple[float | None, int | None]:
    """(années cumulées au club, année d'arrivée)"""
    today = today or date.today()
    spells = club_spells(clubs, team)
    if not spells:
        return None, None
    total = 0
    for c in spells:
        if c["end"]:
            total += max(1, c["end"] - c["start"])  # 2014–2022 = 8 saisons
        else:  # toujours au club : saisons commencées (une saison démarre en août)
            total += max(1, today.year - c["start"] + (1 if today.month >= 8 else 0))
    return float(total), min(c["start"] for c in spells)


SCHEMA = 3  # à augmenter quand les sources changent : toutes les fiches seront refaites


def build_player(name: str, team: str | None, page=None) -> dict:
    """Interroge toutes les sources et consolide."""
    rec = {"name": name, "team": team, "updated_at": now_iso(), "sources": {}, "failed_sources": []}

    def safe(label, fn, *args, default=None):
        try:
            return fn(*args)
        except SourceError:
            rec["failed_sources"].append(label)
            return default

    en_title, en_text, qid = safe("wikipedia_en", wiki_lookup, "en", name, default=(None, None, None))
    en = parse_en(en_text) if en_text else None
    if en_title:
        rec["sources"]["wikipedia_en"] = f"https://en.wikipedia.org/wiki/{en_title.replace(' ', '_')}"
    fr_title, fr_text, qid_fr = safe("wikipedia_fr", wiki_lookup, "fr", name, default=(None, None, None))
    fr = parse_fr(fr_text) if fr_text else None
    if fr_title:
        rec["sources"]["wikipedia_fr"] = f"https://fr.wikipedia.org/wiki/{fr_title.replace(' ', '_')}"
    qid = qid or qid_fr
    wd = safe("wikidata", wikidata, qid) if qid else None
    if qid:
        rec["sources"]["wikidata"] = f"https://www.wikidata.org/wiki/{qid}"
    ar = allrugby.lookup(name, team)
    if ar.get("url"):
        rec["sources"]["allrugby"] = ar["url"]
        rec["position"] = ar.get("position")
        rec["age"] = ar.get("age")
        rec["nationality"] = ar.get("nationality")
    rp = rugbypass(page, name) if page is not None else {}
    if rp.get("url"):
        rec["sources"]["rugbypass"] = rp["url"]

    # --- sélections : la valeur la plus haute (les sources sont souvent en retard)
    caps_by = {k: v for k, v in (("wikipedia_en", en and en["caps"]), ("wikipedia_fr", fr and fr["caps"]),
                                  ("wikidata", wd and wd["caps"]), ("allrugby", ar.get("caps"))) if v is not None}
    # garde-fou : allrugby très au-dessus de Wikipedia = tableau mal lu, on l'écarte
    wiki_caps = [v for k, v in caps_by.items() if k != "allrugby"]
    if "allrugby" in caps_by and (caps_by["allrugby"] > 200 or (wiki_caps and caps_by["allrugby"] > 1.3 * max(wiki_caps) + 10)):
        rec["caps_allrugby_rejected"] = caps_by.pop("allrugby")
    rec["caps_by_source"] = caps_by
    rec["caps"] = max(caps_by.values()) if caps_by else None
    rec["national_team"] = en and en.get("national_team")

    # --- palmarès
    hon = {k: v for k, v in (("wikipedia_en", en and en["honours"]), ("wikipedia_fr", fr and fr["honours"])) if v is not None}
    rec["honours_by_source"] = hon
    rec["honours"] = max(hon.values()) if hon else None

    # --- parcours / ancienneté au club du maillot
    rec["clubs"] = ar.get("clubs") or (en and en["clubs"]) or (wd and wd["clubs"]) or (fr and fr["clubs"]) or []
    if team:
        per_source = {}
        for label, clubs in (("allrugby", ar.get("clubs")), ("wikipedia_en", en and en["clubs"]), ("wikidata", wd and wd["clubs"]), ("wikipedia_fr", fr and fr["clubs"])):
            if clubs:
                y, since = years_at(clubs, team)
                if y is not None:
                    per_source[label] = {"years": y, "since": since}
        rec["years_by_source"] = per_source
        if per_source:
            best = per_source.get("allrugby") or per_source.get("wikipedia_en") or per_source.get("wikidata") or per_source.get("wikipedia_fr")
            rec["years_at_club"], rec["club_since"] = best["years"], best["since"]
        else:
            rec["years_at_club"], rec["club_since"] = None, None
        # le club figure-t-il chez RugbyPass ? (contrôle croisé)
        if rp.get("teams"):
            rec["rugbypass_confirms_club"] = any(same_team(t, team) for t in rp["teams"])

        youth = (en and en["youth"] or []) + (fr and fr["youth"] or [])
        trained = any(same_team(y, team) for y in youth)
        if not trained and ar.get("trained_at"):  # « formé en France à Clermont » (JIFF)
            trained = same_team(ar["trained_at"], team)
        if not trained and ar.get("age") and ar.get("clubs"):  # arrivé au club avant 20 ans
            born = date.today().year - ar["age"]
            trained = any(same_team(c["club"], team) and c["start"] - born < 20 for c in ar["clubs"])
        if not trained and fr and fr.get("trained_where"):
            trained = any(same_team(w, team) for w in fr["trained_where"])
        if not trained and en and en.get("trained_text") and rec["clubs"] and same_team(rec["clubs"][0]["club"], team):
            trained = True
        rec["trained_at_club"] = trained if (youth or en or fr or ar) else None

    rec["captain_text"] = bool((en and en["captain_text"]) or (fr and fr["captain_text"]) or rp.get("captain_text"))
    rec["found"] = bool(en or fr or wd or ar or rp.get("url"))
    # une source en panne : la fiche sera refaite au prochain passage
    rec["schema"] = SCHEMA if not rec["failed_sources"] else 0
    return rec
