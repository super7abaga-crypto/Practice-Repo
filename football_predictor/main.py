"""
main.py — CLI for the Elo-based football predictor.

Commands:
    predict <home_team> <away_team>
    record <home_team> <away_team> <result>     result: home_win | draw | away_win
    ratings                                      (list all current ratings)
"""

import argparse

from elo import match_probabilities, update_ratings
from storage import load_ratings, save_ratings, get_rating, DEFAULT_RATING
from live_data import fetch_matches_by_date, parse_result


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


def cmd_sync(args):
    ratings = load_ratings()

    try:
        events = fetch_matches_by_date(args.date, args.league)
    except Exception as e:
        print(f"Couldn't fetch live data: {e}")
        return

    if not events:
        print("No matches found for that date/league.")
        return

    updated = 0
    for event in events:
        home_team = event.get("strHomeTeam")
        away_team = event.get("strAwayTeam")
        result = parse_result(event)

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

    save_ratings(ratings)
    print(f"\nSynced {updated} finished match(es) for {args.date}.")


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
    sync_p.add_argument("--league", help='e.g. "English Premier League"')
    sync_p.set_defaults(func=cmd_sync)

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
