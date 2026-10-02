# Fatoke Market — grocery delivery demo

This is the same site you've been using in chat, now split into a real
**backend** (Node + Express) and **frontend** (plain HTML/CSS/JS), instead of
everything living in one browser-only file. The UI is unchanged — same
layout, same colours, same flows — but accounts, orders, and the store's
"SMS" log now live on a server instead of in your browser's local storage.

## What's real and what's simulated

**Real:**
- Accounts (signup/login) with hashed passwords and a proper session cookie
- Orders are saved server-side, in a small JSON file database
- Prices are always recalculated on the server from its own product catalog
  — the browser can never submit a price and have it trusted
- A quick sign-in flow that remembers the last signed-in email on this device

**Still simulated** (same as before — see the in-app notes):
- Card / bank transfer / USSD payment — there's a realistic-looking flow
  (bank connection, OTP, etc.) but no money moves and no real bank is
  contacted. Making this real means integrating a licensed Nigerian payment
  aggregator such as **Paystack** or **Flutterwave**.
- The "SMS sent to store" notification — it's logged and shown as a toast,
  but no real text message goes out. Making this real means an account with
  an SMS gateway such as **Termii** or **Africa's Talking**, called from the
  backend (never from the browser, since that would expose the API key).

## Project layout

```
freshmart-app/
├── backend/
│   ├── server.js          # Express app: wires routes, serves the frontend
│   ├── package.json
│   ├── data/
│   │   └── db.json        # flat-file "database" — users, orders, SMS log
│   └── src/
│       ├── products.js    # the product catalog (single source of truth)
│       ├── db.js           # read/write helpers for data/db.json
│       ├── auth.js         # JWT cookie helpers + auth middleware
│       └── routes/
│           ├── auth.js     # signup, login, logout, session check, lookup
│           ├── products.js # GET the catalog
│           ├── orders.js   # place an order, list "my" orders
│           └── store.js    # the store's simulated SMS inbox
└── frontend/
    ├── index.html
    ├── styles.css
    └── app.js              # talks to the backend via fetch()
```

## Running it

You need [Node.js](https://nodejs.org) 18 or newer installed.

```bash
cd backend
npm install
npm start
```

Then open **http://localhost:4000** — the backend serves the frontend
itself, so there's only one address and no CORS setup needed.

To use a different port:

```bash
PORT=5000 npm start
```

### Resetting the demo data

Everything (accounts, orders, the SMS log) lives in
`backend/data/db.json`. To start fresh, stop the server and replace that
file's contents with:

```json
{ "users": {}, "orders": [], "storeSms": [] }
```

## How the pieces fit together

- **`frontend/app.js`** is the same UI logic as before, with every place
  that used to read/write `localStorage` for users, orders, or sessions now
  calling the backend instead (`fetch("/api/...")`). The cart itself still
  lives only in the browser's memory until checkout — that was already true
  in the original version.
- **`backend/src/products.js`** is the one place the product catalog is
  defined. The frontend fetches it on load rather than hard-coding it, and
  every order's prices are recalculated from this file — never trusted from
  the browser.
- **Sessions** use a JWT stored in an `httpOnly` cookie, so the token can't
  be read or stolen by JavaScript running on the page. `backend/src/auth.js`
  is where that's signed, verified, and attached to each request.
- **`backend/data/db.json`** is a flat file, not a real database — good
  enough to run and develop against with zero setup. Swapping it for
  Postgres, MySQL, or MongoDB later only means rewriting `backend/src/db.js`;
  the routes that call it (`getUsers`, `saveUser`, `addOrder`, etc.) would
  stay the same.

## Known limitations, going into production

- `JWT_SECRET` in `backend/src/auth.js` falls back to a dev value — set a
  real one as an environment variable before deploying anywhere public.
- The cookie is not marked `secure`, since this runs over plain HTTP
  locally. That should be turned on once this is served over HTTPS.
- `GET /api/store/notifications` has no access control in this demo, so
  anyone with the URL can see the store's order feed. Before going live,
  put real store-staff authentication in front of it.
- A flat JSON file doesn't handle concurrent writes safely at real scale —
  fine for development and small use, but a proper database is the right
  move before this handles real traffic.

## Making future changes

Since we're building this together over time: tell me what to add or
change, and I'll edit the relevant file(s) directly — whether that's a new
product, a UI tweak, or a new backend route — and re-zip the project for
you to download again.
