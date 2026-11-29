/* ==========================================================================
   MatchLab — frontend logic
   Talks only to the read-only adapter in serve.py, which in turn calls the
   existing engine. No prediction maths lives in this file.
   ========================================================================== */

(() => {
  "use strict";

  const VIEWS = ["dashboard", "banker", "predict", "ratings", "fixtures", "how"];

  const state = {
    health: null,
    ratings: [],
    ratingsLoaded: false,
    ratingsQuery: "",
    ratingsSort: "rating-desc",
    fixturesLoaded: false,
    banker: null,
    bankerLoaded: false,
  };

  /* ---------------------------------------------------------------------
     tiny helpers
     --------------------------------------------------------------------- */

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

  const pct = (v) => `${(v * 100).toFixed(1)}%`;
  const fmt = (n) => new Intl.NumberFormat("en-US").format(Math.round(n));

  function escapeHtml(str) {
    return String(str).replace(/[&<>"']/g, (c) => (
      { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
    ));
  }

  const ICON = {
    alert: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M12 8v5m0 3.5v.5" stroke="currentColor" stroke-width="2" stroke-linecap="round"/><path d="M10.3 3.9 2.5 17.4A1.9 1.9 0 0 0 4.2 20.3h15.6a1.9 1.9 0 0 0 1.7-2.9L13.7 3.9a1.9 1.9 0 0 0-3.4 0Z" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/></svg>',
    check: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="m5 13 4 4L19 7" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    pitch: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2" stroke="currentColor" stroke-width="1.6"/><path d="M12 5v14" stroke="currentColor" stroke-width="1.4" opacity=".6"/><circle cx="12" cy="12" r="3" stroke="currentColor" stroke-width="1.6"/></svg>',
    info: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><circle cx="12" cy="12" r="9" stroke="currentColor" stroke-width="1.7"/><path d="M12 11v5m0-8.2v.4" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
  };

  /* ---------------------------------------------------------------------
     toasts
     --------------------------------------------------------------------- */

  function toast(message, kind = "error") {
    const host = $("#toasts");
    if (!host) return;
    const node = document.createElement("div");
    node.className = `toast is-${kind}`;
    node.innerHTML = `${kind === "error" ? ICON.alert : ICON.check}<span>${escapeHtml(message)}</span>`;
    host.appendChild(node);
    setTimeout(() => {
      node.style.opacity = "0";
      node.style.transform = "translateY(6px)";
      setTimeout(() => node.remove(), 220);
    }, 5200);
  }

  /* ---------------------------------------------------------------------
     api
     --------------------------------------------------------------------- */

  async function api(path) {
    let res;
    try {
      res = await fetch(path, { headers: { Accept: "application/json" } });
    } catch (err) {
      throw Object.assign(new Error("Cannot reach the server. Is it running?"), { code: "offline" });
    }
    let body = null;
    try { body = await res.json(); } catch { /* non-JSON */ }
    if (!res.ok) {
      const detail = body && body.detail;
      const err = new Error(
        (detail && detail.message) || (typeof detail === "string" ? detail : `Request failed (${res.status})`)
      );
      err.status = res.status;
      err.code = (detail && detail.code) || "http_error";
      err.detail = detail;
      throw err;
    }
    return body;
  }

  /* ---------------------------------------------------------------------
     routing
     --------------------------------------------------------------------- */

  function currentView() {
    const id = (location.hash || "#dashboard").slice(1);
    return VIEWS.includes(id) ? id : "dashboard";
  }

  function showView(name, { push = true } = {}) {
    const view = VIEWS.includes(name) ? name : "dashboard";

    $$(".view").forEach((el) => {
      const active = el.id === `view-${view}`;
      el.hidden = !active;
      el.classList.toggle("is-active", active);
    });

    $$(".tab").forEach((tab) => {
      const active = tab.dataset.view === view;
      tab.classList.toggle("is-active", active);
      if (active) tab.setAttribute("aria-current", "page");
      else tab.removeAttribute("aria-current");
    });

    if (push && location.hash !== `#${view}`) location.hash = view;
    window.scrollTo({ top: 0, behavior: "instant" in window ? "instant" : "auto" });

    if (view === "ratings" && !state.ratingsLoaded) loadRatings();
    if (view === "banker" && !state.bankerLoaded) loadBanker();
  }

  /* ---------------------------------------------------------------------
     banker of the day
     --------------------------------------------------------------------- */

  // Each code names the actual obstacle. A missing price is never reported as
  // a failed odds-band check, and "below" is never merged with "above".
  const BANKER_REASONS = {
    no_fixtures:
      "No fixtures were scheduled on this date in any supported competition, so there was nothing to evaluate.",
    no_eligible_selections:
      "Fixtures were evaluated, but no outcome reached the 0.70 model threshold, so no accumulator could be built.",
    no_verified_odds:
      "Selections qualified on the model, but no provider-verified bookmaker price exists for them. MatchLab will not estimate, derive or borrow a price to fill the gap.",
    odds_below_minimum:
      "Qualifying selections were priced, but even the strongest valid combination fell below 2.73, so nothing was published.",
    odds_above_maximum:
      "Qualifying selections were priced, but even the smallest valid combination rose above 5.86, so nothing was published.",
    no_accumulator_in_band:
      "Qualifying selections were priced, but no combination of them landed inside 2.73-5.86 at the verified prices, so nothing was published.",
    fixtures_unavailable:
      "The fixture provider could not be reached. It may be unavailable or rate-limited, so nothing could be evaluated.",
    provisional_candidates:
      "Fixtures were evaluated, but neither club in the strongest fixtures has a rating yet, so those predictions use the default 1500 rating. They are shown as provisional and are not measured predictions.",
    search_incomplete:
      "There were too many qualifying selections to price every combination in one pass, so the accumulator search stopped early. Nothing is published from a partial search.",
    incomplete_prediction: "A fixture was missing usable prediction data, so it was excluded.",
    published: "Published and frozen at the moment shown below.",
  };

  const SELECTION_LABELS = { home_win: "Home win", draw: "Draw", away_win: "Away win" };

  function bankerReason(code) {
    return BANKER_REASONS[code] || "No qualifying accumulator today.";
  }

  function bankerState(kind, title, body) {
    const icon = kind === "unavailable" ? ICON.pitch : ICON.pitch;
    return `<div class="banker-state banker-state-${kind}">
      <div class="banker-state-icon">${icon}</div>
      <p class="banker-state-title">${escapeHtml(title)}</p>
      <p class="banker-state-body">${escapeHtml(body)}</p>
    </div>`;
  }

  function bankerLeg(leg) {
    // Quoted odds are rendered only when the server marked the record
    // verified. A missing price shows as absent, never as a placeholder.
    const price = leg.quoted_odds != null && leg.quoted_odds > 0
      ? `<span class="banker-price">${Number(leg.quoted_odds).toFixed(2)}</span>
         <span class="banker-price-src">${escapeHtml(leg.bookmaker || "")}${leg.quoted_at ? " · " + escapeHtml(leg.quoted_at) : ""}</span>`
      : `<span class="banker-price-missing">price unavailable</span>`;
    return `<li class="banker-leg">
      <div class="banker-leg-main">
        <p class="banker-leg-match">${escapeHtml(leg.home_team)} v ${escapeHtml(leg.away_team)}</p>
        <p class="banker-leg-meta">${escapeHtml(leg.competition || "")}${leg.kickoff_utc ? " · " + escapeHtml(new Date(leg.kickoff_utc).toLocaleString()) : ""}</p>
      </div>
      <div class="banker-leg-side">
        <p class="banker-leg-pick">${escapeHtml(SELECTION_LABELS[leg.selection] || leg.selection)}</p>
        <p class="banker-leg-prob">model ${pct(leg.model_probability)}</p>
      </div>
      <div class="banker-leg-price">${price}</div>
    </li>`;
  }

  // Shown when no accumulator qualifies: the strongest predictions for the
  // date, with model probabilities only. No price, no bookmaker, no claim that
  // these have been priced or that they are a recommended bet.
  function bankerCandidates(list) {
    if (!list || !list.length) return "";
    const rows = list.map((c) => `<li class="banker-candidate">
        <span class="banker-candidate-match">${escapeHtml(c.home_team)} v ${escapeHtml(c.away_team)}${c.provisional ? ' <span class="banker-provisional" title="No rating for at least one club, so the default 1500 was used">provisional</span>' : ""}</span>
        <span class="banker-candidate-pick">${escapeHtml(SELECTION_LABELS[c.selection] || c.selection)}</span>
        <span class="banker-candidate-prob">model ${pct(c.model_probability)}</span>
      </li>`).join("");
    return `<div class="banker-candidates">
      <p class="banker-candidates-title">Strongest predictions on this date</p>
      <ul class="banker-candidate-list">${rows}</ul>
      <p class="banker-candidates-note">Model probabilities only. These carry no verified odds, so they are not a priced accumulator and not a recommendation to bet. A prediction marked provisional is built from the default rating because a club has no rating yet.</p>
    </div>`;
  }

  function bankerCard(record) {
    const legs = (record.legs || []).map(bankerLeg).join("");
    const status = String(record.status || "pending");
    // The combined price is never published. Written provider clarification
    // and a separate CEO approval are both required before that can change,
    // so provider confirmation alone would not authorise it. A withheld price
    // must read as withheld, never as 0.00.
    const total = record.combined_odds != null
      ? `<span class="banker-total-value">${Number(record.combined_odds).toFixed(2)}</span>
          <span class="banker-total-label">combined odds</span>`
      : `<span class="banker-total-label">combined price withheld pending provider clarification and separate CEO approval</span>`;
    return `<article class="banker-card">
      <header class="banker-card-head">
        <div>
          <p class="banker-kicker">Banker Of The Day · ${escapeHtml(record.date)}</p>
          <span class="banker-badge banker-badge-${escapeHtml(status)}">${escapeHtml(status)}</span>
        </div>
        <div class="banker-total">${total}</div>
      </header>
      <ol class="banker-legs">${legs}</ol>
      <footer class="banker-card-foot">
        <span>Published ${escapeHtml(record.published_at || "")}</span>
        <span>Individual model probabilities are shown per selection. They are not a promise about the accumulator.</span>
      </footer>
    </article>`;
  }

  function renderBankerPerformance(perf) {
    const box = $("#banker-performance");
    if (!box) return;
    if (!perf || !perf.total_published) {
      box.innerHTML = `<p class="banker-perf-empty">No accumulators have been published yet. The record starts with the first qualified day.</p>`;
      return;
    }
    const rate = perf.win_rate == null ? "—" : pct(perf.win_rate);
    const cells = [
      ["Published", perf.total_published],
      ["Won", perf.won],
      ["Lost", perf.lost],
      ["Void", perf.void],
      ["Pending", perf.pending],
      ["Win rate", rate],
      ["Odds range", perf.odds_min != null ? `${Number(perf.odds_min).toFixed(2)}–${Number(perf.odds_max).toFixed(2)}` : "—"],
      ["Longest win run", perf.longest_win_streak],
      ["Longest losing run", perf.longest_loss_streak],
    ];
    box.innerHTML = `<dl class="banker-perf-grid">${cells
      .map(([label, value]) => `<div class="banker-perf-cell"><dt>${escapeHtml(label)}</dt><dd>${escapeHtml(String(value))}</dd></div>`)
      .join("")}</dl>`;
  }

  function renderBanker(data) {
    const panel = $("#banker-panel");
    if (!panel) return;
    panel.setAttribute("aria-busy", "false");

    const dateLine = data.date
      ? `<p class="banker-state-date">${escapeHtml(data.date)}</p>`
      : "";
    if (data.state === "available" && data.today) {
      panel.innerHTML = bankerCard(data.today);
    } else if (data.state === "no_qualified_selection") {
      panel.innerHTML = bankerState(
        "none",
        "No qualified Banker today",
        bankerReason(data.reason)
      ) + dateLine + bankerCandidates(data.candidates);
    } else {
      panel.innerHTML = bankerState(
        "unavailable",
        "Banker unavailable today",
        bankerReason(data.reason)
      ) + dateLine + bankerCandidates(data.candidates);
    }
    renderBankerPerformance(data.performance);
  }

  async function loadBanker() {
    const panel = $("#banker-panel");
    if (!panel) return;
    panel.setAttribute("aria-busy", "true");
    try {
      const data = await api("/api/banker");
      state.banker = data;
      state.bankerLoaded = true;
      renderBanker(data);
    } catch (err) {
      state.bankerLoaded = true;
      panel.setAttribute("aria-busy", "false");
      panel.innerHTML = bankerState("unavailable", "Banker unavailable", err.message);
      renderBankerPerformance(null);
    }
  }

  /* ---------------------------------------------------------------------
     health + engine constants
     --------------------------------------------------------------------- */

  async function loadHealth() {
    const pill = $("#status-pill");
    const text = $("#status-text");
    try {
      const h = await api("/api/health");
      state.health = h;

      pill.classList.remove("is-warn");
      pill.classList.add("is-ok");
      text.textContent = h.api_key_configured ? "live data ready" : "ratings only";
      pill.title = h.api_key_configured
        ? "Engine online, football-data.org key configured"
        : "Engine online. No football-data.org key set, so live fixtures are unavailable.";

      // engine constants are read from the engine, never hardcoded in the UI
      $$("[data-engine]").forEach((node) => {
        const key = node.dataset.engine;
        if (h.engine && h.engine[key] !== undefined) node.textContent = h.engine[key];
      });

      $("#footer-engine").textContent =
        `Elo · home +${h.engine.home_advantage} · K=${h.engine.k_factor} · default ${h.engine.default_rating}`;

      renderStats();
    } catch (err) {
      pill.classList.remove("is-ok");
      pill.classList.add("is-warn");
      text.textContent = "offline";
      pill.title = err.message;
      toast(err.message);
    }
  }

  function renderStats() {
    const h = state.health;
    const host = $("#dash-stats");
    if (!h || !host) return;

    const ratings = state.ratings;
    const spread = ratings.length > 1 ? ratings[0].rating - ratings[ratings.length - 1].rating : 0;

    host.setAttribute("aria-busy", "false");
    host.innerHTML = `
      <div class="stat">
        <span class="stat-label">Teams rated</span>
        <span class="stat-value">${fmt(h.ratings_count)}</span>
        <span class="stat-note">${h.ratings_count ? "in ratings.json" : "run a backfill to populate"}</span>
      </div>
      <div class="stat">
        <span class="stat-label">Rating spread</span>
        <span class="stat-value">${h.ratings_count ? fmt(spread) : "—"}</span>
        <span class="stat-note">top team vs bottom team</span>
      </div>
      <div class="stat">
        <span class="stat-label">Engine</span>
        <span class="stat-value">Elo</span>
        <span class="stat-note">home +${h.engine.home_advantage} · K ${h.engine.k_factor}</span>
      </div>
      <div class="stat">
        <span class="stat-label">Live fixtures</span>
        <span class="stat-value">${h.api_key_configured ? "On" : "Off"}</span>
        <span class="stat-note ${h.api_key_configured ? "" : "warn"}">${
          h.api_key_configured ? "football-data.org connected" : "no API key set"
        }</span>
      </div>`;
  }

  /* ---------------------------------------------------------------------
     ratings
     --------------------------------------------------------------------- */

  async function loadRatings() {
    try {
      const data = await api("/api/ratings");
      state.ratings = data.teams;
      state.ratingsLoaded = true;

      const list = $("#team-list");
      if (list) {
        list.innerHTML = data.teams
          .map((t) => `<option value="${escapeHtml(t.team)}"></option>`)
          .join("");
      }

      renderStrongest();
      renderRatingsTable();
      renderStats();
    } catch (err) {
      state.ratingsLoaded = true;
      const panel = $("#ratings-panel");
      if (panel) {
        panel.setAttribute("aria-busy", "false");
        panel.innerHTML = emptyState(
          "Could not load ratings",
          escapeHtml(err.message),
          null
        );
      }
      renderStrongest();
      toast(err.message);
    }
  }

  function renderStrongest() {
    const host = $("#strongest-list");
    if (!host) return;
    host.setAttribute("aria-busy", "false");

    if (!state.ratings.length) {
      host.innerHTML = `<li class="empty" style="border:0;padding:18px 8px;text-align:left">
        <p class="empty-title" style="font-size:.88rem">No ratings yet</p>
        <p style="font-size:.82rem">Backfill results from the CLI to populate the table.</p>
      </li>`;
      return;
    }

    host.innerHTML = state.ratings
      .slice(0, 5)
      .map(
        (t) => `<li class="rank-item">
          <span class="rank-num" aria-hidden="true"></span>
          <span class="rank-name">${escapeHtml(t.team)}</span>
          <span class="rank-rating">${Math.round(t.rating)}</span>
        </li>`
      )
      .join("");
  }

  function sortRatings(list) {
    const arr = [...list];
    switch (state.ratingsSort) {
      case "rating-asc": return arr.sort((a, b) => a.rating - b.rating);
      case "name-asc": return arr.sort((a, b) => a.team.localeCompare(b.team));
      default: return arr.sort((a, b) => b.rating - a.rating);
    }
  }

  function renderRatingsTable() {
    const panel = $("#ratings-panel");
    const count = $("#ratings-count");
    if (!panel) return;

    panel.setAttribute("aria-busy", "false");

    if (!state.ratings.length) {
      if (count) count.textContent = "";
      panel.innerHTML = emptyState(
        "No team ratings yet",
        "ratings.json is empty, so every team is still at the default. Backfill some results and reload.",
        "python main.py backfill 2025-08-01 2026-05-31 --competition PL"
      );
      return;
    }

    const q = state.ratingsQuery.trim().toLowerCase();
    const filtered = sortRatings(
      q ? state.ratings.filter((t) => t.team.toLowerCase().includes(q)) : state.ratings
    );

    if (count) {
      count.textContent = q
        ? `${filtered.length} of ${state.ratings.length}`
        : `${state.ratings.length} teams`;
    }

    if (!filtered.length) {
      panel.innerHTML = emptyState(
        "No matches",
        `No team name contains “${escapeHtml(state.ratingsQuery)}”.`,
        null
      );
      return;
    }

    const values = state.ratings.map((t) => t.rating);
    const lo = Math.min(...values);
    const hi = Math.max(...values);
    const span = hi - lo || 1;

    const rows = filtered
      .map((t) => {
        const width = 8 + ((t.rating - lo) / span) * 92; // keep a visible minimum
        return `<tr>
          <td class="cell-rank" data-label="Rank">${String(state.ratings.indexOf(t) + 1).padStart(2, "0")}</td>
          <td class="cell-team" data-label="Team">${escapeHtml(t.team)}</td>
          <td class="cell-bar" data-label="Relative">
            <div class="rating-bar">
              <span class="track"><span class="fill" style="width:${width.toFixed(1)}%"></span></span>
              <span class="num">${Math.round(t.rating)}</span>
            </div>
          </td>
        </tr>`;
      })
      .join("");

    panel.innerHTML = `<div class="table-scroll"><table class="ratings">
      <thead><tr><th scope="col">Rank</th><th scope="col">Team</th><th scope="col">Rating</th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>`;
  }

  function emptyState(title, body, command) {
    return `<div class="empty">
      <div class="empty-icon">${ICON.pitch}</div>
      <p class="empty-title">${title}</p>
      <p>${body}</p>
      ${command ? `<code style="display:block;margin-top:14px;padding:11px 13px;border-radius:9px;background:var(--bg);border:1px solid var(--border);font-family:var(--mono);font-size:.8rem;color:var(--green);overflow-x:auto;white-space:nowrap;text-align:left">${escapeHtml(command)}</code>` : ""}
    </div>`;
  }

  /* ---------------------------------------------------------------------
     prediction
     --------------------------------------------------------------------- */

  function resultCard(d) {
    const { probabilities: p, lean } = d;
    const flat = lean.margin_over_next < 0.05;

    const rows = [
      { key: "is-home", label: `<b>${escapeHtml(d.home_team)}</b> win`, value: p.home_win },
      { key: "is-draw", label: "Draw", value: p.draw },
      { key: "is-away", label: `<b>${escapeHtml(d.away_team)}</b> win`, value: p.away_win },
    ]
      .map(
        (r) => `<div class="prob ${r.key}">
          <span class="prob-label"><span class="swatch"></span>${r.label}</span>
          <span class="prob-value">${pct(r.value)}</span>
          <span class="prob-track"><span class="prob-fill" style="width:${(r.value * 100).toFixed(1)}%"></span></span>
        </div>`
      )
      .join("");

    const unrated = [];
    if (d.home_is_unrated) unrated.push(escapeHtml(d.home_team));
    if (d.away_is_unrated) unrated.push(escapeHtml(d.away_team));

    return `<div class="result-card">
      <div class="result-top">
        <div class="team-row">
          <div class="team">
            <div class="team-name">${escapeHtml(d.home_team)}</div>
            <div class="team-meta">home · ${Math.round(d.home_rating)}</div>
          </div>
          <span class="versus">VS</span>
          <div class="team team-away">
            <div class="team-name">${escapeHtml(d.away_team)}</div>
            <div class="team-meta">away · ${Math.round(d.away_rating)}</div>
          </div>
        </div>
      </div>

      <div class="stack" aria-hidden="true">
        <span class="s-home" style="width:${(p.home_win * 100).toFixed(1)}%"></span>
        <span class="s-draw" style="width:${(p.draw * 100).toFixed(1)}%"></span>
        <span class="s-away" style="width:${(p.away_win * 100).toFixed(1)}%"></span>
      </div>

      <div class="lean ${flat ? "is-flat" : ""}">
        ${flat ? "Too close to call" : `Lean: ${escapeHtml(lean.label)} ${pct(lean.probability)}`}
        <small>${flat ? `${pct(lean.margin_over_next)} separates the top two` : `+${pct(lean.margin_over_next)} over next`}</small>
      </div>

      <div class="probs" style="margin-top:18px">${rows}</div>

      ${
        unrated.length
          ? `<div class="result-note">${ICON.info}<span>${
              unrated.length === 1 ? `${unrated[0]} is` : `${unrated.join(" and ")} are`
            } not in ratings.json yet, so ${unrated.length === 1 ? "it is" : "they are"} scored at the default of ${state.health ? state.health.engine.default_rating : 1500}. Record results to sharpen this.</span></div>`
          : `<div class="result-note">${ICON.info}<span>Probabilities always sum to 100%. They describe the model's distribution, not a guaranteed outcome.</span></div>`
      }
    </div>`;
  }

  async function runPredict(home, away, target) {
    const btn = target.closest(".panel")?.querySelector('button[type="submit"]') ||
                $("#predict-form button[type=submit]");
    if (btn) { btn.disabled = true; btn.dataset.label = btn.textContent; btn.textContent = "Predicting…"; }
    target.innerHTML = `<div class="skeleton" style="height:190px;border-radius:var(--r)"></div>`;

    try {
      const data = await api(`/api/predict?home=${encodeURIComponent(home)}&away=${encodeURIComponent(away)}`);
      target.innerHTML = resultCard(data);
    } catch (err) {
      target.innerHTML = `<div class="empty">
        <div class="empty-icon">${ICON.alert}</div>
        <p class="empty-title">Prediction failed</p>
        <p>${escapeHtml(err.message)}</p>
      </div>`;
      toast(err.message);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = btn.dataset.label || "Predict"; }
    }
  }

  function wireForm(formId, resultId, swapId) {
    const form = $(formId);
    const result = $(resultId);
    if (!form || !result) return;

    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const home = form.elements.home.value.trim();
      const away = form.elements.away.value.trim();
      if (!home || !away) {
        toast("Enter both a home and an away team.");
        return;
      }
      runPredict(home, away, result);
    });

    const swap = $(swapId);
    if (swap) {
      swap.addEventListener("click", () => {
        const h = form.elements.home.value;
        form.elements.home.value = form.elements.away.value;
        form.elements.away.value = h;
        form.elements.home.focus();
      });
    }
  }

  /* ---------------------------------------------------------------------
     fixtures
     --------------------------------------------------------------------- */

  async function loadFixtures() {
    const host = $("#fixtures-body");
    const btn = $("#fx-load");
    if (!host) return;

    const competition = $("#fx-competition").value;
    const from = $("#fx-from").value;
    const to = $("#fx-to").value;

    const params = new URLSearchParams({ competition });
    if (from) params.set("date_from", from);
    if (to) params.set("date_to", to);

    // The health check already told us whether live data is configured. Asking
    // anyway would paint a red 503 in the console for a state we can predict,
    // so render the setup card straight away instead.
    if (state.health && state.health.api_key_configured === false) {
      host.innerHTML = apiKeyCard();
      return;
    }

    btn.disabled = true;
    const original = btn.textContent;
    btn.textContent = "Loading…";
    host.innerHTML = `<div class="fixture-grid">${'<div class="skeleton" style="height:132px;border-radius:var(--r)"></div>'.repeat(6)}</div>`;

    try {
      const data = await api(`/api/matches?${params.toString()}`);
      state.fixturesLoaded = true;

      if (!data.count) {
        host.innerHTML = emptyState(
          "No fixtures in that range",
          "football-data.org returned no matches for this competition and date range. Try widening the dates."
        );
        return;
      }

      host.innerHTML = `<p class="count" style="margin-bottom:12px;text-align:left">
        ${data.count} match${data.count === 1 ? "" : "es"} · ${data.finished} finished · ${data.count - data.finished} scheduled
      </p>
      <div class="fixture-grid">${data.matches.map(fixtureCard).join("")}</div>`;
    } catch (err) {
      if (err.code === "api_key_missing") {
        host.innerHTML = apiKeyCard();
      } else {
        host.innerHTML = emptyState("Could not load fixtures", escapeHtml(err.message));
        toast(err.message);
      }
    } finally {
      btn.disabled = false;
      btn.textContent = original;
    }
  }

  function apiKeyCard() {
    return `<div class="setup-card">
      <h3>Live fixtures need an API key</h3>
      <p>The engine is fine, but football-data.org requires a free key before it will serve match lists.</p>
      <code>export FOOTBALL_DATA_API_KEY=your_key_here</code>
      <p style="margin-top:10px">Get one free at
        <a href="https://www.football-data.org/client/register" target="_blank" rel="noopener noreferrer">football-data.org/client/register</a>,
        then restart the server.</p>
    </div>`;
  }

  function fixtureCard(m) {
    const p = m.probabilities;
    const when = m.utc_date ? new Date(m.utc_date) : null;
    const stamp = when && !isNaN(when)
      ? when.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })
      : "date TBC";

    const sc = m.score || {};
    const pens = sc.penalties || null;
    const scored = sc.home != null && sc.away != null;

    // Cup ties carry a stage, not a plain matchday. Show it so a semi-final is
    // never mistaken for a league fixture; leagues keep their old look.
    let stageChip = "";
    if (m.stage && m.stage !== "REGULAR_SEASON" && m.stage_label) {
      const md = (m.stage === "LEAGUE_STAGE" || m.stage === "GROUP_STAGE") && m.matchday
        ? ` · MD ${m.matchday}` : "";
      stageChip = `<span class="badge stage">${escapeHtml(m.stage_label + md)}</span>`;
    }

    let badge = '<span class="badge">Scheduled</span>';
    if (pens) {
      // Settled from the spot. Only an explicit winner may claim a win: DRAW,
      // null or any unexpected value stays neutral rather than defaulting to
      // a home win.
      if (sc.outcome === "home_win") badge = '<span class="badge ok">Home win</span>';
      else if (sc.outcome === "away_win") badge = '<span class="badge ok">Away win</span>';
      else badge = '<span class="badge">Penalties</span>';
    }
    else if (m.result === "home_win") badge = '<span class="badge ok">Home win</span>';
    else if (m.result === "away_win") badge = '<span class="badge ok">Away win</span>';
    else if (m.result === "draw") badge = '<span class="badge ok">Draw</span>';
    else if (m.status === "IN_PLAY" || m.status === "PAUSED") badge = '<span class="badge live">Live</span>';

    let scoreLine = "";
    if (scored) {
      const suffix = pens ? ` ${pens.home}–${pens.away} pens`
                   : sc.duration === "EXTRA_TIME" ? " aet" : "";
      scoreLine = `<div class="fixture-score"><span>${sc.home}</span><span class="v">–</span><span>${sc.away}</span>${suffix ? `<span class="suffix">${escapeHtml(suffix)}</span>` : ""}</div>`;
    }

    return `<article class="fixture">
      <div class="fixture-top"><span>${escapeHtml(stamp)}</span><span class="fixture-badges">${stageChip}${badge}</span></div>
      <div class="fixture-teams">
        <span class="t">${escapeHtml(m.home_team)}</span>
        <span class="v">VS</span>
        <span class="t">${escapeHtml(m.away_team)}</span>
      </div>
      ${scoreLine}
      <div class="mini-stack" aria-hidden="true">
        <span class="s-home" style="width:${(p.home_win * 100).toFixed(1)}%"></span>
        <span class="s-draw" style="width:${(p.draw * 100).toFixed(1)}%"></span>
        <span class="s-away" style="width:${(p.away_win * 100).toFixed(1)}%"></span>
      </div>
      <div class="mini-legend">
        <span class="h">${pct(p.home_win)}</span>
        <span>${pct(p.draw)}</span>
        <span class="a">${pct(p.away_win)}</span>
      </div>
    </article>`;
  }

  /* ---------------------------------------------------------------------
     wiring
     --------------------------------------------------------------------- */

  function init() {
    $$(".tab").forEach((tab) =>
      tab.addEventListener("click", () => showView(tab.dataset.view))
    );
    $$("[data-goto]").forEach((btn) =>
      btn.addEventListener("click", () => showView(btn.dataset.goto))
    );
    window.addEventListener("hashchange", () => showView(currentView(), { push: false }));

    wireForm("#quick-form", "#quick-result", "#q-swap");
    wireForm("#predict-form", "#predict-result", "#p-swap");

    const search = $("#ratings-search");
    if (search) {
      let t;
      search.addEventListener("input", (e) => {
        clearTimeout(t);
        const value = e.target.value;
        t = setTimeout(() => {
          state.ratingsQuery = value;
          renderRatingsTable();
        }, 140);
      });
    }

    const sort = $("#ratings-sort");
    if (sort) {
      sort.addEventListener("change", (e) => {
        state.ratingsSort = e.target.value;
        renderRatingsTable();
      });
    }

    const fxLoad = $("#fx-load");
    if (fxLoad) fxLoad.addEventListener("click", loadFixtures);

    showView(currentView(), { push: false });
    loadHealth();
    loadRatings();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
