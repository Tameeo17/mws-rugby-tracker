"""Mise à jour complète : python -m scraper.run

Variables d'environnement (facultatives) :
  MAX_NEW_EVENTS   événements passés à rattraper par exécution (80)
  MAX_PRODUCTS     pages produit à lire par exécution (150)
  MAX_PLAYERS      fiches joueurs à (re)construire par exécution (150)
  PLAYER_REFRESH_DAYS  âge maximum d'une fiche joueur (30)
"""
from __future__ import annotations

import os
import sys
import traceback
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from playwright.sync_api import sync_playwright

from . import espn, mws, players
from .common import load, now_iso, save

MAX_NEW_EVENTS = int(os.environ.get("MAX_NEW_EVENTS", 80))
MAX_PRODUCTS = int(os.environ.get("MAX_PRODUCTS", 150))
MAX_PLAYERS = int(os.environ.get("MAX_PLAYERS", 150))
MAX_IMAGE_EVENTS = int(os.environ.get("MAX_IMAGE_EVENTS", 40))
PLAYER_REFRESH_DAYS = int(os.environ.get("PLAYER_REFRESH_DAYS", 30))


def log(*a):
    print(datetime.now().strftime("%H:%M:%S"), *a, flush=True)


def main() -> int:
    events = load("events.json", {})
    sales = load("sales.json", {})
    people = load("players.json", {})
    overrides = load("overrides.json", {})
    meta = load("meta.json", {})
    errors = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(locale="fr-FR", timezone_id="Europe/Paris",
                                  viewport={"width": 1400, "height": 1000})
        page = ctx.new_page()

        # 1. découverte des événements
        # tant que tout l'historique n'est pas récupéré, on déroule la liste complète des ventes passées
        backfill = not meta.get("backfill_done")
        live, past = mws.discover(page, set() if backfill else set(events), max_clicks=60 if backfill else 6)
        log(f"découverte : {len(live)} en cours, {len(past)} passés visibles")

        # 2. pages d'événement : en cours + passés inconnus ou pas encore clôturés
        todo = list(live)
        todo += [s for s in past if s not in events or events[s].get("status") != "ended"][:MAX_NEW_EVENTS]
        todo += [s for s, e in events.items() if e.get("status") == "live" and s not in todo]
        # rattrapage des photos de maillots pour les ventes enregistrées avant leur ajout
        no_img = {s["event"] for s in sales.values() if "image" not in s}
        todo += [s for s in events if s in no_img and s not in todo][:MAX_IMAGE_EVENTS]
        for slug in todo:
            try:
                ev = mws.scrape_event(page, slug)
                n = mws.merge_event(ev, events, sales)
                log(f"événement {slug} : {n} maillots joueurs ({events[slug]['status']})")
            except Exception as e:
                errors.append(f"event {slug}: {e}")
                log("ERREUR", slug, e)

        if backfill and len(past) > 100 and all(events.get(x, {}).get("status") == "ended" for x in past):
            meta["backfill_done"] = True
            log("historique complet récupéré")

        # 3. numéro et taille des maillots
        missing = [s for s in sales.values() if not s.get("details_checked")][:MAX_PRODUCTS]
        for s in missing:
            try:
                s.update(mws.scrape_product(page, s["id"]))
                s["details_checked"] = True
            except Exception as e:
                errors.append(f"product {s['id']}: {e}")
        log(f"détails produits : {len(missing)}")

        # 4. résultats des matchs (ESPN)
        cache = {}
        for slug, ev in events.items():
            if ev.get("game") or len(ev.get("teams", [])) < 2:
                continue
            tries = ev.get("game_tries", 0)
            if tries >= 4 and ev.get("status") == "ended":
                continue
            ev["game_tries"] = tries + 1
            try:
                g = espn.find_game(ev["teams"], ev.get("match_date"), cache)
                if g:
                    det = espn.game_details(g)
                    if det:
                        ev["game"] = det
                        log(f"match trouvé : {slug} -> {det['league']} {det['type']}")
            except Exception as e:
                errors.append(f"espn {slug}: {e}")

        # contexte du match pour chaque maillot
        for s in sales.values():
            ev = events.get(s["event"], {})
            g = ev.get("game")
            if not g:
                continue
            p = espn.player_in_game(g, s["player"], s.get("team"))
            res = espn.result_for(g, s.get("team"))
            score = " - ".join(f"{c['team']} {c['score']}" for c in g["competitors"])
            s["match"] = {
                "result": res,
                "score": score,
                "type": g["type"],
                "league": g["league"],
                "tries": p["tries"] if p else None,
                "starter": p["starter"] if p else None,
                "captain": p["captain"] if p else None,
                "jersey_espn": p["jersey"] if p else None,
            }

        # 5. fiches joueurs
        latest = {}
        for s in sorted(sales.values(), key=lambda x: x.get("match_date") or ""):
            latest[s["player_id"]] = s
        cutoff = datetime.now(timezone.utc) - timedelta(days=PLAYER_REFRESH_DAYS)
        stale = [pid for pid, s in latest.items()
                 if pid not in people or people[pid].get("team") != s.get("team")
                 or people[pid].get("schema") != players.SCHEMA
                 or datetime.fromisoformat(people[pid]["updated_at"]) < cutoff]
        # priorité : joueurs avec une enchère en cours, puis les plus vendus
        live_ids = {s["player_id"] for s in sales.values() if s.get("status") == "live"}
        counts = Counter(s["player_id"] for s in sales.values())
        stale.sort(key=lambda pid: (pid not in live_ids, pid in people, -counts[pid]))
        rp_page = ctx.new_page()
        for pid in stale[:MAX_PLAYERS]:
            s = latest[pid]
            try:
                people[pid] = players.build_player(s["player"], s.get("team"), rp_page)
            except Exception as e:
                errors.append(f"player {pid}: {e}")
                log("ERREUR joueur", pid, e)
        log(f"fiches joueurs mises à jour : {min(len(stale), MAX_PLAYERS)} / {len(stale)} à faire")
        browser.close()

    # capitanat constaté sur les feuilles de match ESPN
    cap = defaultdict(int)
    for s in sales.values():
        if (s.get("match") or {}).get("captain"):
            cap[s["player_id"]] += 1
    for pid, rec in people.items():
        rec["captain_matches"] = cap.get(pid, 0)
        rec["captain"] = bool(rec.get("captain_text") or rec["captain_matches"])
        for k, v in overrides.get(pid, {}).items():  # corrections manuelles éventuelles
            rec[k] = v
        rec["overridden"] = sorted(overrides.get(pid, {}))

    meta.update({
        "updated_at": now_iso(),
        "events": len(events),
        "sales": len(sales),
        "players": len(people),
        "live_sales": sum(1 for s in sales.values() if s.get("status") == "live"),
        "last_errors": errors[-30:],
    })
    save("events.json", events)
    save("sales.json", sales)
    save("players.json", people)
    save("meta.json", meta)
    log(f"terminé : {len(events)} événements, {len(sales)} maillots, {len(people)} joueurs, {len(errors)} erreurs")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(1)
