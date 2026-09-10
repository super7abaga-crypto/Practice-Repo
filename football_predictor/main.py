"""
main.py — CLI for the Elo-based football predictor.

Commands:
    predict <home_team> <away_team>
    record <home_team> <away_team> <result>     result: home_win | draw | away_win
    ratings                                      (list all current ratings)
"""

import argparse
import os

from elo import match_probabilities, update_ratings
from storage import load_ratings, save_ratings, get_rating, DEFAULT_RATING
from live_data import fetch_matches, parse_result, get_team_names, DEFAULT_COMPETITION


def cmd_predict(args):
    ratings = load_ratings()
    home_rating = get_rating(ratings, args.home_team)
    away_rating = get_rating(ratings, args.away_team)

    probs = match_probabilities(home_rating, away_rating)

    print(f"\n{args.home_team} (rating {home_rating}) vs {args.away_team} (rating {away_rating})")
    print(f"  {args.home_team} win: {probs['home_win']:.1%}")
    print(f"  Draw:              {probs['draw']:.1%}")
    print(f"  {args.away_team} win: {probs['away_win']:.1%}")


def cmd_record(args):
    ratings = load_ratings()
    home_rating = get_rating(ratings, args.home_team)
    away_rating = get_rating(ratings, args.away_team)

    new_home, new_away = update_ratings(home_rating, away_rating, args.result)

    ratings[args.home_team] = new_home
    ratings[args.away_team] = new_away
    save_ratings(ratings)

    print(f"Updated: {args.home_team} {home_rating} -> {new_home}")
    print(f"Updated: {args.away_team} {away_rating} -> {new_away}")


def cmd_ratings(args):
    ratings = load_ratings()
    if not ratings:
        print("No teams recorded yet. Everyone starts at", DEFAULT_RATING)
        return

    for team, rating in sorted(ratings.items(), key=lambda kv: kv[1], reverse=True):
        print(f"{rating:>7.1f}  {team}")


def _require_api_key(args) -> str | None:
    api_key = args.api_key or os.environ.get("FOOTBALL_DATA_API_KEY")
    if not api_key:
        print("No API key provided. Pass --api-key, or set the FOOTBALL_DATA_API_KEY")
        print("environment variable. Get a free key at https://www.football-data.org/client/register")
    return api_key


def _apply_matches(ratings: dict, matches: list[dict]) -> int:
    """
    Runs every finished match through update_ratings, in whatever order
    the list is already in (fetch_matches sorts chronologically, which
    matters — ratings must evolve in the order matches actually happened).
    Returns how many matches were actually applied.
    """
    updated = 0
    for match in matches:
        home_team, away_team = get_team_names(match)
        result = parse_result(match)

        if result is None:
            print(f"  (not finished yet) {home_team} vs {away_team}")
            continue

        home_rating = get_rating(ratings, home_team)
        away_rating = get_rating(ratings, away_team)
        new_home, new_away = update_ratings(home_rating, away_rating, result)
        ratings[home_team] = new_home
        ratings[away_team] = new_away
        updated += 1
        print(f"  {home_team} vs {away_team}: {result} -> ratings updated")

    return updated


def cmd_sync(args):
    api_key = _require_api_key(args)
    if not api_key:
        return

    ratings = load_ratings()

    try:
        matches = fetch_matches(api_key, args.competition, date_from=args.date)
    except Exception as e:
        print(f"Couldn't fetch live data: {e}")
        return

    if not matches:
        print("No matches found for that date/competition.")
        return

    updated = _apply_matches(ratings, matches)
    save_ratings(ratings)
    print(f"\nSynced {updated} finished match(es) for {args.date}.")


def cmd_backfill(args):
    api_key = _require_api_key(args)
    if not api_key:
        return

    ratings = load_ratings()

    try:
        matches = fetch_matches(api_key, args.competition, date_from=args.date_from, date_to=args.date_to)
    except Exception as e:
        print(f"Couldn't fetch live data: {e}")
        return

    if not matches:
        print("No matches found for that date range/competition.")
        return

    print(f"Found {len(matches)} match(es) from {args.date_from} to {args.date_to}. Processing in order...\n")
    updated = _apply_matches(ratings, matches)
    save_ratings(ratings)
    print(f"\nBackfilled {updated} finished match(es).")


def cmd_upcoming(args):
    api_key = _require_api_key(args)
    if not api_key:
        return

    ratings = load_ratings()

    try:
        matches = fetch_matches(api_key, args.competition, date_from=args.date_from, date_to=args.date_to)
    except Exception as e:
        print(f"Couldn't fetch live data: {e}")
        return

    if not matches:
        print("No matches found for that date range/competition.")
        return

    scheduled = [m for m in matches if parse_result(m) is None]

    if not scheduled:
        print("No upcoming (not-yet-played) matches found in that range — they may all be finished already.")
        return

    print(f"{len(scheduled)} upcoming match(es) from {args.date_from} to {args.date_to}:\n")

    for match in scheduled:
        home_team, away_team = get_team_names(match)
        home_rating = get_rating(ratings, home_team)
        away_rating = get_rating(ratings, away_team)
        probs = match_probabilities(home_rating, away_rating)

        print(f"{home_team} vs {away_team}")
        print(f"  {home_team} win: {probs['home_win']:.1%}  |  Draw: {probs['draw']:.1%}  |  {away_team} win: {probs['away_win']:.1%}")
        print()


def build_parser():
    parser = argparse.ArgumentParser(prog="predictor", description="Elo-based football match predictor")
    subparsers = parser.add_subparsers(dest="command", required=True)

    predict_p = subparsers.add_parser("predict", help="Predict a match outcome")
    predict_p.add_argument("home_team")
    predict_p.add_argument("away_team")
    predict_p.set_defaults(func=cmd_predict)

    record_p = subparsers.add_parser("record", help="Record a match result and update ratings")
    record_p.add_argument("home_team")
    record_p.add_argument("away_team")
    record_p.add_argument("result", choices=["home_win", "draw", "away_win"])
    record_p.set_defaults(func=cmd_record)

    ratings_p = subparsers.add_parser("ratings", help="List all current ratings")
    ratings_p.set_defaults(func=cmd_ratings)

    sync_p = subparsers.add_parser("sync", help="Pull real results for a date and update ratings")
    sync_p.add_argument("date", help="YYYY-MM-DD")
    sync_p.add_argument("--competition", default=DEFAULT_COMPETITION,
                         help="PL, PD, BL1, SA, FL1, DED, PPL, ELC, BSA, CL, EC, WC (default: PL)")
    sync_p.add_argument("--api-key", help="football-data.org API key (or set FOOTBALL_DATA_API_KEY)")
    sync_p.set_defaults(func=cmd_sync)

    backfill_p = subparsers.add_parser("backfill", help="Pull all results in a date range and update ratings")
    backfill_p.add_argument("date_from", help="YYYY-MM-DD")
    backfill_p.add_argument("date_to", help="YYYY-MM-DD")
    backfill_p.add_argument("--competition", default=DEFAULT_COMPETITION,
                             help="PL, PD, BL1, SA, FL1, DED, PPL, ELC, BSA, CL, EC, WC (default: PL)")
    backfill_p.add_argument("--api-key", help="football-data.org API key (or set FOOTBALL_DATA_API_KEY)")
    backfill_p.set_defaults(func=cmd_backfill)

    upcoming_p = subparsers.add_parser("upcoming", help="Predict every scheduled match in a date range")
    upcoming_p.add_argument("date_from", help="YYYY-MM-DD")
    upcoming_p.add_argument("date_to", help="YYYY-MM-DD")
    upcoming_p.add_argument("--competition", default=DEFAULT_COMPETITION,
                             help="PL, PD, BL1, SA, FL1, DED, PPL, ELC, BSA, CL, EC, WC (default: PL)")
    upcoming_p.add_argument("--api-key", help="football-data.org API key (or set FOOTBALL_DATA_API_KEY)")
    upcoming_p.set_defaults(func=cmd_upcoming)

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
