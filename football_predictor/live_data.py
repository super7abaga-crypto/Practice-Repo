"""
live_data.py — fetches real match results from TheSportsDB's public API,
instead of relying on results being typed in by hand.

TheSportsDB offers a free tier using a shared demo key ("3") for basic,
non-commercial use — no account needed. Docs: https://www.thesportsdb.com/api.php
"""

import requests

BASE_URL = "https://www.thesportsdb.com/api/v1/json/3"


def fetch_matches_by_date(date: str, league: str | None = None) -> list[dict]:
    """
    Fetch all matches scheduled/played on a given date (YYYY-MM-DD).
    Optionally filter to one league by name, e.g. "English Premier League".

    Returns a list of raw event dicts from the API (empty list if none found).
    """
    url = f"{BASE_URL}/eventsday.php"
    params = {"d": date}
    if league:
        params["l"] = league

    response = requests.get(url, params=params, timeout=10)
    response.raise_for_status()  # raises an exception on a bad HTTP status (4xx/5xx)

    data = response.json()
    return data.get("events") or []  # the API returns {"events": null} when there are none


def parse_result(event: dict) -> str | None:
    """
    Converts one raw API event into "home_win" / "draw" / "away_win",
    or None if the match hasn't finished yet (no final score posted).
    """
    home_score = event.get("intHomeScore")
    away_score = event.get("intAwayScore")

    if home_score is None or away_score is None:
        return None

    home_score, away_score = int(home_score), int(away_score)

    if home_score > away_score:
        return "home_win"
    elif away_score > home_score:
        return "away_win"
    else:
        return "draw"
