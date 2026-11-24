# Licensing request — football-data.org derived ratings

**Status: NOT SENT. No response received. Permission is NOT confirmed.**

The terms of service are silent on caching derived data and publishing
predictions. Silence is not permission, so this request must be answered before
derived ratings are treated as permanently licensed.

## Why it cannot be sent from here

There is no authorised mail route in this working environment, so the request
below is drafted and preserved rather than sent. It needs to be sent from a
channel the organisation controls, and any reply stored alongside this file.

## Contact

- Operator: Freitag Web Tec UG, Oberweg 5, 35469 Allendorf (Lumda), Germany
- Published addresses on `https://www.football-data.org/about`:
  `daniel@football-data.org`, `info@football-data.org`
- The site's own contact page directs correspondence to `daniel@football-data.org`

## Draft request

> **Subject: Permission to store derived ratings and publish predictions (free tier)**
>
> Hello,
>
> I maintain a small, non-commercial football prediction site built on the
> football-data.org v4 API (free tier). It fetches finished matches for PL, PD,
> BL1, SA, FL1, CL, DED and PPL, and computes its own Elo ratings from those
> results.
>
> Two things are stored and published, and I would like written confirmation
> that both are acceptable:
>
> 1. **Stored:** a JSON file of our own Elo ratings per club, derived from
>    finished results, regenerated periodically. It contains no match list,
>    no fixture feed and no copy of your response payloads — only one number
>    per club plus a match count.
> 2. **Published:** win/draw/loss probabilities computed from those ratings,
>    shown on a public read-only page. Match names, dates and scores are
>    displayed for context.
>
> The attribution "Football data provided by the Football-Data.org API" appears
> in the site footer, and the API key is kept in server environment variables
> only, never in the repository or the browser.
>
> Could you confirm whether storing derived ratings and publishing predictions
> in this way is permitted under the free tier, and whether anything else is
> required (attribution placement, caching limits, retention)?
>
> Thank you for the service.
>
> [name, site URL, date]

## What the terms actually say

Read from the General Terms and Conditions (last updated 1 June 2018) served
with registration:

| Clause | Requirement | Our status |
| --- | --- | --- |
| §7.1 | Attribution "Football data provided by the Football-Data.org API" in a visible location | **Compliant** — site footer |
| §6 | Credentials must not be stored in public repositories | **Compliant** — Render env vars only |
| §2.3 | Key applies to a single application/domain | **Compliant** — one service |
| §3 | Fair use; no excessive load | **Compliant** — ~32 requests per rebuild |

A search of the full terms text for `cache`, `stor`, `redistribut`, `reproduce`,
`derivat`, `commercial`, `resell` and `scrap` returned **no matches**. The
document does not address derived data at all, in either direction.

## Until a reply arrives

- Treat the derived-ratings licence as **unconfirmed**, not granted.
- The attribution stays in place regardless.
- If the site ever becomes commercial, re-request explicitly before continuing.
