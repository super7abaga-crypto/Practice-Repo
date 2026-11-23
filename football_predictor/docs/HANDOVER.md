# Handover report — frontend redesign

**Project:** `football_predictor`
**Branch:** `feature/frontend-redesign`
**Commit:** `eb62158`
**Status:** complete, awaiting management review. Not merged. Not deployed.

---

## 1. Initial frontend audit

**Finding: there was no frontend to redesign.**

The audit was run before any file was created. The directory contained:

```
football_predictor/
├── Prediction.txt      32 KB   saved console output, not used by the code
├── README.md            2 KB
├── elo.py               3 KB   rating maths
├── live_data.py         3 KB   football-data.org client
├── main.py              8 KB   argparse CLI
├── requirements.txt     9 B    requests
└── storage.py           1 KB   ratings.json read/write
```

| Question | Answer |
| --- | --- |
| Frontend framework | None. No HTML, CSS, JS, or template engine anywhere in the project. |
| Pages / routes | None. Five CLI subcommands: `predict`, `record`, `ratings`, `sync`, `backfill`, `upcoming`. |
| Styling | None. Output is `print()` to stdout. |
| Frontend ↔ backend communication | None. There is no backend service; the CLI calls the engine functions directly in-process. |
| Existing features | Elo prediction, rating updates, ratings listing, live sync, backfill, upcoming-match prediction. |
| Data layer | `ratings.json` (flat `team -> rating` dict), plus football-data.org v4 over HTTPS. |

Because the deliverable was "frontend", the only faithful interpretation was to
**build one**, wrapping the existing engine rather than changing it.

### Boundary item requiring approval

A browser cannot call Python functions, so a serving layer is unavoidable. I added
`serve.py`, a **read-only adapter** that imports `elo.py`, `storage.py` and
`live_data.py` and returns their output as JSON.

- It contains **no** prediction maths. Every probability comes from
  `elo.match_probabilities()`, called exactly as `main.py` calls it.
- No existing file was edited to make it work. `elo.py`, `storage.py`,
  `live_data.py` and `main.py` are byte-identical to `main`.
- Per §6, this addition is flagged for approval before merge.

---

## 2. Design improvements

**Visual identity.** Deep pitch-night surfaces (`#0A101C` → `#131F33`) with a
grass-green signal colour (`#22C55E`) and sky blue (`#38BDF8`) reserved for the
away side. Green and blue therefore carry consistent meaning across every chart:
green = home, blue = away, slate = draw.

**Typography.** Inter/system sans for prose, JetBrains Mono for every number, so
ratings and percentages align in columns and read as data rather than text.

**Structure.** Five views behind a sticky tab bar: Dashboard, Predict, Ratings,
Fixtures, How it works. On narrow screens the tabs become a horizontally
scrollable strip rather than a hamburger, which keeps every destination one tap
away.

**Components.** One card system (border, radius, shadow, header row), one button
system (primary/ghost/link), one input system with a green focus ring, one
skeleton loader, one empty-state component, one toast component.

**Motion.** A 320 ms view rise, a 600 ms probability-bar fill, a 140 ms search
debounce, and hover lifts on cards. All of it collapses to zero under
`prefers-reduced-motion`.

**Explaining the numbers.** Each prediction shows a three-colour stacked bar, the
three probabilities as labelled rows, a "lean" chip naming the most likely
outcome, and the margin over the runner-up. When the top two are within 5 points
the chip switches to "Too close to call" in amber instead of overstating
confidence. Unrated teams are tagged so nobody mistakes a 1500 default for a real
rating.

---

## 3. Files changed

Added on `feature/frontend-redesign`:

| File | Purpose |
| --- | --- |
| `web/index.html` | 5 views, semantic markup, ARIA labels, skip link |
| `web/styles.css` | Design tokens, responsive layout, components, skeletons |
| `web/app.js` | Routing, API calls, rendering, state, toasts |
| `serve.py` | Read-only FastAPI adapter (see §1) |
| `tests/test_web.py` | 9 API contract tests |
| `requirements-web.txt` | Web + test dependencies, kept separate from `requirements.txt` |
| `docs/screenshots/*.png` | 9 captures (desktop, tablet, mobile) |
| `README.md` | +29 lines documenting how to run the web UI |

Modified: `README.md` only (documentation).

Unmodified: `elo.py`, `storage.py`, `live_data.py`, `main.py`, `requirements.txt`,
`Prediction.txt`.

---

## 4. Screenshots

In `docs/screenshots/`:

- `desktop-dashboard.png` — hero, four stat cards, quick predict, strongest teams
- `desktop-predict.png` — result card with stacked bar, lean chip, three bars
- `desktop-ratings.png` — 18-team table with relative rating bars
- `desktop-fixtures.png` — API-key setup state
- `desktop-how.png` — explainer
- `tablet-dashboard.png` — 820 px
- `mobile-dashboard.png`, `mobile-predict.png`, `mobile-ratings.png` — 390 px

Screenshots were taken against **real data**: ratings seeded by running 306 real
finished Bundesliga matches through the project's own `elo.update_ratings`. No
number in any screenshot is invented. `ratings.json` is gitignored and was not
committed.

---

## 5. Mobile and desktop testing

Tested with a real headless Chromium at three widths.

| Viewport | Horizontal overflow | Console errors | Layout |
| --- | --- | --- | --- |
| 390 × 844 (mobile) | 0 px | 0 | Cards stack, tabs scroll, ratings table becomes stacked rows |
| 820 × 1180 (tablet) | 0 px | 0 | Two-column split collapses, stat grid reflows to 2×2 |
| 1440 × 900 (desktop) | 0 px | 0 | Full split layout, table view |

Interactions verified: tab navigation, hash routing, quick-predict submit,
full-page predict submit, swap button (confirmed values swap), ratings search
filter (`18` → `1 of 18`), sort selector, fixtures load, toast dismissal.

---

## 6. Tests, lint, type-check, build

| Check | Result |
| --- | --- |
| `pytest -q` | **9 passed** in 0.58 s |
| `python -m compileall` | All modules compile |
| `node --check web/app.js` | Valid |
| Production build | N/A — the frontend is plain HTML/CSS/JS with no bundler, so there is no build step to run |
| Linter / type checker | None configured in this project; not added, to avoid introducing tooling outside frontend scope |

The 9 tests assert response shape for every endpoint the UI reads, that
probabilities sum to 1, that `lean` matches the highest probability, that
identical teams return 400, and that a missing API key returns a structured 503.

Empty-state path tested separately with `ratings.json` removed: dashboard shows
0 teams, ratings view shows the exact backfill command to run, and prediction
still returns default-based probabilities with an explanatory note. Zero console
errors in that state too.

---

## 7. Remaining limitations

1. **Fixtures need an API key.** `FOOTBALL_DATA_API_KEY` must be set, same as the
   CLI's `sync`. Without it the page explains how to get one. Not a regression —
   the CLI has always required it.
2. **No `record` action in the UI.** Recording a result writes to `ratings.json`.
   That is a state-changing operation and outside a read-only adapter's remit, so
   it stays CLI-only for now. Adding it needs an explicit decision on write access.
3. **No JS unit tests.** There is no JS test framework in the project. Coverage is
   at the API contract layer plus scripted browser checks; adding Jest/Vitest
   would mean introducing a build toolchain.
4. **README staleness (pre-existing, not fixed).** The README documents
   TheSportsDB with `--league "English Premier League"`, but `live_data.py` uses
   football-data.org with `--competition PL` and an API key. Documentation bug in
   the existing project, outside frontend scope. Worth fixing separately.
5. **Team name matching is exact.** `predict` matches `ratings.json` keys
   verbatim, so "Bayern Munich" will not find "FC Bayern München". This is engine
   behaviour, unchanged; the UI's datalist helps by offering real names.

---

## 8. Confirmation

**No backend business logic, prediction algorithm, model evaluation, database
schema or API contract was modified.** `elo.py`, `storage.py`, `live_data.py` and
`main.py` are unchanged from `main` (`git diff --stat` shows only `README.md`).
No existing functionality was removed. No prediction results or statistics were
fabricated; all displayed values come from the engine or from real match data.

Not merged into `main`. Not deployed.
