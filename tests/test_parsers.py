from datetime import date

from scraper import espn, mws, players
from scraper.common import parse_price, same_person, same_team


def test_price():
    assert parse_price("1 416 €") == 1416
    assert parse_price("574 €") == 574
    assert parse_price("1 416,50 €") == 1416.5
    assert parse_price("") is None


def test_card_ended():
    c = mws.parse_card("Porté\nSigné\nCiaran Donoghue\nEnchère gagnante\n574 €\nTerminée")
    assert c["name"] == "Ciaran Donoghue" and c["price"] == 574 and c["ended"] and c["worn"] and c["signed"]
    assert mws.is_player_item(c)


def test_card_live_and_filters():
    c = mws.parse_card("Porté\nSigné\nHarry Plummer\nASM Clermont Auvergne - RC Toulonnais\nEnchère actuelle\n171 €\n4 jours restants")
    assert c["name"] == "Harry Plummer" and c["price"] == 171 and not c["ended"]
    squad = mws.parse_card("Signé\nSquad Signed Shirt\nEnchère actuelle\n175 €\n4 jours restants")
    assert not mws.is_player_item(squad)
    prepared = mws.parse_card("Préparé\nSigné\nAntoine Dupont\nFrance Rugby - South African Rugby\nEnchère actuelle\n1 416 €\n1 jour restant")
    assert not mws.is_player_item(prepared)  # seulement les maillots portés


def test_remaining_and_slug():
    assert mws.parse_remaining("4j 7h").total_seconds() == (4 * 24 + 7) * 3600
    assert mws.parse_remaining("1 jour restant").days == 1
    assert mws.match_date_from_slug("14-11-2026-bath-rugby-gloucester") == "2026-11-14"


def test_merge_event():
    events, sales = {}, {}
    ev = {"slug": "x", "title": "A - B", "teams": ["A", "B"], "owner_team": "Bath Rugby", "match_date": "2026-11-14",
          "ended_at": None, "end_estimate": "2026-12-09T10:00:00+00:00", "status": "live", "scraped_at": "t1",
          "products": [dict(mws.parse_card("Porté\nSigné\nWill Muir\nEnchère actuelle\n100 €\n2 jours restants"), id="p1")]}
    assert mws.merge_event(ev, events, sales) == 1
    assert sales["p1"]["snapshots"] == [["t1", 100]]
    ev2 = dict(ev, ended_at="2026-12-09T11:00:00+01:00", status="ended", scraped_at="t2",
               products=[dict(mws.parse_card("Porté\nSigné\nWill Muir\nEnchère gagnante\n397 €\nTerminée"), id="p1")])
    mws.merge_event(ev2, events, sales)
    s = sales["p1"]
    assert s["status"] == "ended" and s["price"] == 397 and s["snapshots"][-1][1] == 397 and s["team"] == "Bath Rugby"


def test_teams_people():
    assert same_team("RC Toulonnais", "Toulon")
    assert same_team("ASM Clermont Auvergne", "Clermont Auvergne")
    assert same_team("France Rugby", "France")
    assert same_team("South African Rugby", "South Africa")
    assert not same_team("Bath Rugby", "Bristol Bears")
    assert not same_team("France Rugby", "South Africa")
    assert same_person("Léon Darricarrère", "Leon Darricarrere")
    assert not same_person("Jack Woods", "Jack Harrison")


EN = """{{Infobox rugby biography
| name = Charles Ollivon
| youthclubs1 = [[Saint-Pée-sur-Nivelle]]
| youthclubs2 = [[Aviron Bayonnais]]
| years1 = 2013–2014
| clubs1 = [[Aviron Bayonnais|Bayonne]]
| apps1 = 20
| years2 = 2014–
| clubs2 = [[RC Toulon|Toulon]]
| apps2 = 150
| nationalyears1 = 2013
| nationalteam1 = [[France national under-20 rugby union team|France U20]]
| nationalcaps1 = 10
| nationalyears2 = 2014–
| nationalteam2 = [[France national rugby union team|France]]
| nationalcaps2 = 45
}}
'''Charles Ollivon''' is a French rugby union player. He captained France during the 2020 Six Nations.
== Honours ==
; France
* [[2022 Six Nations Championship|Six Nations]]: 2022
* Grand Slam: 2022
== References ==
"""


def test_en_infobox():
    r = players.parse_en(EN)
    assert r["caps"] == 45
    assert [c["club"] for c in r["clubs"]] == ["Bayonne", "Toulon"]
    assert r["clubs"][1]["start"] == 2014 and r["clubs"][1]["end"] is None
    assert r["honours"] == 2 and r["captain_text"]
    y, since = players.years_at(r["clubs"], "RC Toulonnais", today=date(2026, 12, 5))
    assert since == 2014 and y == 13
    assert any(same_team(y, "Aviron Bayonnais") for y in r["youth"])


def test_match_type():
    assert espn.match_type("French Top 14", "Final", False) == "Finale"
    assert espn.match_type("French Top 14", "Semi-final", False) == "Phase finale"
    assert espn.match_type("Nations Championship", "", True) == "Test-match"
    assert espn.match_type("Investec Champions Cup", "", False) == "Coupe d'Europe"
    assert espn.match_type("French Top 14", "", False) == "Championnat"


def test_result_for():
    g = {"competitors": [{"team": "Clermont Auvergne", "score": "40"}, {"team": "Toulon", "score": "14"}], "players": {}}
    assert espn.result_for(g, "ASM Clermont Auvergne") == "V"
    assert espn.result_for(g, "RC Toulonnais") == "D"
