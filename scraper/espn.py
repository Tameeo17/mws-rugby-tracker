"""Résultats des matchs via l'API publique d'ESPN (score, vainqueur, type de
match, titulaires, capitaine, essais par joueur)."""
from __future__ import annotations

import re
from collections import Counter
from datetime import date, timedelta

import requests

from .common import norm, same_person, same_team

API = "https://site.api.espn.com/apis/site/v2/sports/rugby"
HEADERS = {"User-Agent": "Mozilla/5.0 (mws-rugby-tracker; usage personnel)"}

TEST_WORDS = re.compile(r"international|nations|six nations|rugby championship|world cup|lions|test|autumn|summer tour", re.I)
EURO_WORDS = re.compile(r"champions cup|challenge cup|european", re.I)
FINAL_WORDS = re.compile(r"\bfinal\b|finale", re.I)
KO_WORDS = re.compile(r"semi|demi|quarter|quart|play-?off|barrage|knockout|round of 16", re.I)


def _get(url: str, params: dict | None = None) -> dict:
    r = requests.get(url, params=params, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.json()


def day_games(d: date, cache: dict) -> list[dict]:
    key = d.strftime("%Y%m%d")
    if key not in cache:
        try:
            j = _get(f"{API}/scorepanel", {"dates": key})
        except Exception:
            return []
        games = []
        for lg in j.get("scores", []):
            league = (lg.get("leagues") or [{}])[0]
            for e in lg.get("events", []):
                comp = (e.get("competitions") or [{}])[0]
                teams = [c.get("team", {}).get("displayName", "") for c in comp.get("competitors", [])]
                games.append({
                    "id": e.get("id"),
                    "league_name": league.get("name"),
                    "league_slug": league.get("slug"),
                    "date": e.get("date"),
                    "teams": teams,
                })
        cache[key] = games
    return cache[key]


def find_game(teams: list[str], match_date: str, cache: dict) -> dict | None:
    if len(teams) < 2 or not match_date:
        return None
    d0 = date.fromisoformat(match_date)
    for delta in (0, 1, -1, 2, -2):
        for g in day_games(d0 + timedelta(days=delta), cache):
            gt = g["teams"]
            if len(gt) == 2 and (
                (same_team(teams[0], gt[0]) and same_team(teams[1], gt[1]))
                or (same_team(teams[0], gt[1]) and same_team(teams[1], gt[0]))
            ):
                return g
    return None


def match_type(league: str, notes: str, both_national: bool) -> str:
    text = f"{league} {notes}"
    if FINAL_WORDS.search(notes or "") and not KO_WORDS.search(notes or ""):
        return "Finale"
    if KO_WORDS.search(notes or ""):
        return "Phase finale"
    if both_national or TEST_WORDS.search(league or ""):
        return "Test-match"
    if EURO_WORDS.search(text):
        return "Coupe d'Europe"
    return "Championnat"


def game_details(g: dict) -> dict | None:
    try:
        s = _get(f"{API}/{g['league_slug']}/summary", {"event": g["id"]})
    except Exception:
        return None
    comp = (s.get("header", {}).get("competitions") or [{}])[0]
    status = comp.get("status", {}).get("type", {})
    if status and not status.get("completed", True):
        return None  # match pas encore terminé
    competitors = [
        {
            "team": c.get("team", {}).get("displayName"),
            "score": c.get("score"),
            "winner": c.get("winner"),
            "home": c.get("homeAway") == "home",
        }
        for c in comp.get("competitors", [])
    ]
    notes = " ".join(
        [n.get("headline", "") for n in comp.get("notes", []) if isinstance(n, dict)]
        + [str(s.get("header", {}).get("gameNote", ""))]
    )
    tries = Counter()
    for d in comp.get("details", []) or []:
        if (d.get("type", {}).get("text") or "").lower().startswith("try"):
            for p in d.get("participants", []) or []:
                nm = (p.get("athlete") or {}).get("displayName")
                if nm:
                    tries[norm(nm)] += 1
    players = {}
    for ro in s.get("rosters", []) or []:
        team = ro.get("team", {}).get("displayName")
        for p in ro.get("roster", []) or []:
            ath = p.get("athlete") or {}
            nm = ath.get("displayName")
            if not nm:
                continue
            players[norm(nm)] = {
                "name": nm,
                "team": team,
                "jersey": p.get("jersey"),
                "starter": bool(p.get("starter")),
                "captain": bool(p.get("captain")),
                "tries": tries.get(norm(nm), 0),
            }
    league = s.get("header", {}).get("league", {}).get("name") or g.get("league_name") or ""
    return {
        "espn_id": g["id"],
        "league": league,
        "date": g.get("date"),
        "competitors": competitors,
        "type": match_type(league, notes, both_national=bool(TEST_WORDS.search(league))),
        "notes": notes.strip(),
        "players": players,
    }


def player_in_game(details: dict, name: str, team: str | None) -> dict | None:
    if not details:
        return None
    p = details["players"].get(norm(name))
    if p:
        return p
    for cand in details["players"].values():
        if same_person(cand["name"], name) and (not team or same_team(cand["team"] or "", team)):
            return cand
    return None


def result_for(details: dict, team: str | None) -> str | None:
    """'V', 'D' ou 'N' pour l'équipe du joueur."""
    if not details or not team:
        return None
    comps = details["competitors"]
    mine = next((c for c in comps if same_team(c["team"] or "", team)), None)
    other = next((c for c in comps if c is not mine), None)
    if not mine or not other:
        return None
    try:
        a, b = float(mine["score"]), float(other["score"])
    except (TypeError, ValueError):
        return None
    return "V" if a > b else "D" if a < b else "N"
