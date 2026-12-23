"""db — MatchLab's persistent storage layer (Phase 1).

Nothing in the running website imports this package yet. `serve.py` still reads
`ratings.json` and the versioned snapshot exactly as before, so the public site
and its prediction maths are untouched by this work.

Layout:

    connection.py     DSN from the environment; failure types
    validation.py     what a valid rating, score and result is
    migrate.py        numbered SQL migrations, checksummed and locked
    repository.py     the only reader/writer of the tables
    import_ratings.py moving the existing ratings in, with provenance
    cli.py            operator entry point (`python3 -m db.cli ...`)
    schema/*.sql      the schema itself
"""
