"""db.cli — operator commands for the storage layer.

    python3 -m db.cli migrate        apply pending migrations
    python3 -m db.cli import         import data/ratings_snapshot.json (idempotent)
    python3 -m db.cli verify         compare stored baselines with the file
    python3 -m db.cli status         connection, migration and row counts
    python3 -m db.cli history [team] recent rating updates

Every command prints a plain summary and exits non-zero on failure, so a Render
cron job or a human both get an unambiguous signal.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from db import migrate as migrations
from db.connection import DatabaseError, connect, database_url, describe
from db.import_ratings import DEFAULT_SNAPSHOT, import_ratings_file, verify_preserved
from db.repository import RatingsRepository
from db.validation import ValidationError


def _open():
    conn = connect()
    return conn


def cmd_migrate(args) -> int:
    conn = _open()
    try:
        result = migrations.migrate(conn)
        if result.applied:
            print(f"applied: {', '.join(result.applied)}")
        else:
            print("schema up to date")
        return 0
    finally:
        conn.close()


def cmd_import(args) -> int:
    conn = _open()
    try:
        migrations.migrate(conn)
        repo = RatingsRepository(conn)
        outcome = import_ratings_file(repo, Path(args.path), source_kind=args.kind)
        print(outcome.summary())
        if not outcome.created:
            print("already imported (same file contents); nothing written")
        return 0
    finally:
        conn.close()


def cmd_verify(args) -> int:
    conn = _open()
    try:
        repo = RatingsRepository(conn)
        differences = verify_preserved(repo, Path(args.path))
        if differences:
            print(f"{len(differences)} difference(s):")
            for line in differences:
                print(f"  - {line}")
            return 1
        print("stored baselines match the ratings file")
        return 0
    finally:
        conn.close()


def cmd_status(args) -> int:
    dsn, env_var = database_url()
    info = describe(dsn, env_var)
    print(f"target: {info.user}@{info.host}:{info.port}/{info.database} (from ${info.env_var})")

    conn = _open()
    try:
        pending = tuple(migrations.pending(conn))
        repo = RatingsRepository(conn)
        report = repo.health(pending)
        print(report.summary())
        if report.pending_migrations:
            print(f"pending migrations: {', '.join(report.pending_migrations)}")
        return 0 if report.connected else 1
    finally:
        conn.close()


def cmd_history(args) -> int:
    conn = _open()
    try:
        repo = RatingsRepository(conn)
        rows = repo.get_history(args.team, limit=args.limit)
        if not rows:
            print("no rating updates recorded")
            return 0
        for row in rows:
            print(
                f"{row['applied_at']:%Y-%m-%d %H:%M} "
                f"{row['home_team']} {row['home_goals']}-{row['away_goals']} {row['away_team']} "
                f"({row['result']}) | home {row['home_rating_before']} -> {row['home_rating_after']}, "
                f"away {row['away_rating_before']} -> {row['away_rating_after']}"
            )
        return 0
    finally:
        conn.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="db.cli", description="MatchLab storage commands")
    sub = parser.add_subparsers(dest="command", required=True)

    migrate_p = sub.add_parser("migrate", help="apply pending migrations")
    migrate_p.set_defaults(func=cmd_migrate)

    import_p = sub.add_parser("import", help="import a ratings file")
    import_p.add_argument("path", nargs="?", default=str(DEFAULT_SNAPSHOT))
    import_p.add_argument("--kind", default="snapshot", choices=["snapshot", "ratings_file", "manual"])
    import_p.set_defaults(func=cmd_import)

    verify_p = sub.add_parser("verify", help="compare stored baselines with a ratings file")
    verify_p.add_argument("path", nargs="?", default=str(DEFAULT_SNAPSHOT))
    verify_p.set_defaults(func=cmd_verify)

    status_p = sub.add_parser("status", help="connection and row counts")
    status_p.set_defaults(func=cmd_status)

    history_p = sub.add_parser("history", help="recent rating updates")
    history_p.add_argument("team", nargs="?")
    history_p.add_argument("--limit", type=int, default=20)
    history_p.set_defaults(func=cmd_history)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (DatabaseError, ValidationError, migrations.MigrationError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
