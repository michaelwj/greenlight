const $ = (sel) => document.querySelector(sel);
const TOKEN_KEY = "fa_parent_token";
const FILTER_KEY = "gl_parent_filters";
const REFRESH_MS = 45000;

let token = localStorage.getItem(TOKEN_KEY) || "";
let activeTab = "review";

// Filters are shared between Review and History so "show me Alice" sticks as
// you move between tabs. `kid` applies to both; `status` and `days` only to
// History (Review is always "everything waiting").
const filters = loadFilters();
let kidsCache = null;

function loadFilters() {
  const defaults = { kid: "", status: "", days: 7 };
  try {
    return { ...defaults, ...JSON.parse(localStorage.getItem(FILTER_KEY) || "{}") };
  } catch {
    return defaults;
  }
}

function saveFilters() {
  localStorage.setItem(FILTER_KEY, JSON.stringify(filters));
}

// ---------- API ----------

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
      ...(options.headers || {}),
    },
  });
  if (response.status === 401) {
    setLoggedIn(false);
    throw new Error("Session expired — sign in again.");
  }
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(payload.detail || `HTTP ${response.status}`);
  }
  return payload;
}

const get = (path) => api(path);
const post = (path, body) => api(path, { method: "POST", body: JSON.stringify(body || {}) });
const put = (path, body) => api(path, { method: "PUT", body: JSON.stringify(body || {}) });
const del = (path) => api(path, { method: "DELETE" });

async function loadKids(force = false) {
  if (kidsCache && !force) return kidsCache;
  try {
    kidsCache = await get("/api/children");
  } catch {
    kidsCache = kidsCache || [];
  }
  // A filter pointing at a kid that no longer exists would hide everything.
  if (filters.kid && !kidsCache.some((kid) => kid.id === filters.kid)) {
    filters.kid = "";
    saveFilters();
  }
  return kidsCache;
}

function kidName(id) {
  const kid = (kidsCache || []).find((k) => k.id === id);
  return kid ? kid.display_name : "";
}

// ---------- UI helpers ----------

let toastTimer;
function toast(message, isError = false, action = null) {
  const node = $("#toast");
  node.textContent = message;
  node.style.borderColor = isError ? "var(--bad)" : "var(--panel-border)";
  if (action) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "toast-action";
    button.textContent = action.label;
    button.addEventListener("click", async () => {
      node.classList.add("hidden");
      try {
        await action.run();
      } catch (err) {
        toast(err.message, true);
      }
    });
    node.append(button);
  }
  node.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => node.classList.add("hidden"), action ? 6000 : 3500);
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function htmlToElement(html) {
  const template = document.createElement("template");
  template.innerHTML = html.trim();
  return template.content.firstElementChild;
}

function minutesLabel(seconds) {
  if (!seconds) return "?";
  return `${Math.ceil(seconds / 60)} min`;
}

function timeAgo(iso) {
  if (!iso) return "";
  const diff = Date.now() - new Date(iso).getTime();
  const minutes = Math.round(diff / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.round(hours / 24);
  if (days < 7) return `${days} d ago`;
  return new Date(iso).toLocaleDateString();
}

const STATUS_CHIPS = {
  approved: ["ok", "approved"],
  available: ["ok", "on plex"],
  downloading: ["ok", "downloading"],
  needs_review: ["warn", "needs review"],
  analyzing: ["warn", "analyzing"],
  submitted: ["warn", "submitted"],
  rejected: ["bad", "denied"],
  failed: ["bad", "failed"],
  removed: ["", "removed"],
  expired: ["", "no longer on plex"],
};

function statusChip(item) {
  const [cls, label] = STATUS_CHIPS[item.status] || ["", item.status];
  return `<span class="chip ${cls}">${label}</span>`;
}

function setBadge(count) {
  const badge = $("#reviewBadge");
  if (!badge) return;
  badge.textContent = count > 99 ? "99+" : String(count);
  badge.hidden = !count;
  document.title = count ? `(${count}) Greenlight — Parent` : "Greenlight — Parent";
}

// Remove a card without yanking the page: fade it out in place, then drop it.
function leaveCard(card, onDone) {
  // Removing a focused element (the deny reason box) makes browsers re-anchor
  // the scroll position; blur first so the page stays exactly where it is.
  if (card.contains(document.activeElement)) document.activeElement.blur();
  card.classList.add("leaving");
  card.addEventListener(
    "transitionend",
    () => {
      card.remove();
      if (onDone) onDone();
    },
    { once: true }
  );
  // Safety net if transitions are disabled (reduced motion, old browsers).
  setTimeout(() => {
    if (card.isConnected) {
      card.remove();
      if (onDone) onDone();
    }
  }, 400);
}

// ---------- Auth ----------

function setLoggedIn(loggedIn) {
  $("#loginPanel").classList.toggle("hidden", loggedIn);
  $("#appPanels").classList.toggle("hidden", !loggedIn);
  if (!loggedIn) {
    localStorage.removeItem(TOKEN_KEY);
    token = "";
    setBadge(0);
  }
}

$("#loginBtn").addEventListener("click", async () => {
  token = $("#tokenInput").value.trim();
  if (!token) return toast("Paste a token first", true);
  try {
    await get("/api/youtube-requests/pending");
    localStorage.setItem(TOKEN_KEY, token);
    $("#tokenInput").value = "";
    setLoggedIn(true);
    renderReview();
  } catch (err) {
    toast(err.message, true);
  }
});

$("#tokenInput").addEventListener("keydown", (event) => {
  if (event.key === "Enter") $("#loginBtn").click();
});

$("#logoutBtn").addEventListener("click", () => setLoggedIn(false));

// ---------- Tabs ----------

const renderers = {
  review: renderReview,
  history: renderHistory,
  kids: renderKids,
  channels: renderChannels,
  digest: renderDigest,
  settings: renderSettings,
};

document.querySelectorAll(".tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t === tab));
    document.querySelectorAll(".tabpane").forEach((pane) => pane.classList.add("hidden"));
    const name = tab.dataset.tab;
    activeTab = name;
    $(`#tab-${name}`).classList.remove("hidden");
    renderers[name]();
  });
});

// ---------- Filter bar ----------

const HISTORY_STATUSES = [
  ["", "Any status"],
  ["active", "Approved / on Plex"],
  ["needs_review", "Needs review"],
  ["rejected", "Denied"],
  ["failed", "Failed"],
  ["downloading", "Downloading"],
  ["expired", "No longer on Plex"],
];

const HISTORY_RANGES = [
  [1, "Today"],
  [3, "3 days"],
  [7, "7 days"],
  [30, "30 days"],
  [90, "90 days"],
  [365, "1 year"],
];

function filterBar(tab) {
  const kids = kidsCache || [];
  const chip = (value, label) =>
    `<button class="fchip ${filters.kid === value ? "active" : ""}" data-kid="${escapeHtml(value)}">${label}</button>`;
  const kidChips =
    kids.length > 1
      ? `<div class="fchips">${chip("", "All kids")}${kids
          .map((kid) => chip(kid.id, `👤 ${escapeHtml(kid.display_name)}`))
          .join("")}</div>`
      : "";
  const selects =
    tab === "history"
      ? `<div class="fselects">
          <select data-filter="status" aria-label="Status">${HISTORY_STATUSES.map(
            ([value, label]) =>
              `<option value="${value}" ${filters.status === value ? "selected" : ""}>${label}</option>`
          ).join("")}</select>
          <select data-filter="days" aria-label="Time range">${HISTORY_RANGES.map(
            ([value, label]) =>
              `<option value="${value}" ${Number(filters.days) === value ? "selected" : ""}>${label}</option>`
          ).join("")}</select>
        </div>`
      : "";
  if (!kidChips && !selects) return "";
  return `<div class="filterbar">${kidChips}${selects}</div>`;
}

function wireFilterBar(pane, onChange) {
  pane.querySelectorAll(".filterbar .fchip").forEach((button) => {
    button.addEventListener("click", () => {
      filters.kid = button.dataset.kid;
      saveFilters();
      pane.querySelectorAll(".filterbar .fchip").forEach((b) => b.classList.toggle("active", b === button));
      onChange();
    });
  });
  pane.querySelectorAll("[data-filter]").forEach((select) => {
    select.addEventListener("change", () => {
      const key = select.dataset.filter;
      filters[key] = key === "days" ? Number(select.value) : select.value;
      saveFilters();
      onChange();
    });
  });
}

function filterSummary(shown, total, noun) {
  if (!total) return "";
  const who = filters.kid ? ` for ${escapeHtml(kidName(filters.kid))}` : "";
  const count = shown === total ? `${total}` : `${shown} of ${total}`;
  return `<p class="listmeta">${count} ${noun}${who}</p>`;
}

// ---------- Request cards ----------

// Maintenance actions by status: kill anything stuck in the pipeline, retry
// failed downloads without re-screening. "remove" frees the duplicate check
// so the same video can be requested again.
function maintenanceButtons(item) {
  const buttons = [];
  if (item.status === "failed" || item.status === "downloading") {
    buttons.push(`<button data-action="retry-download" class="secondary">Retry download</button>`);
  }
  if (item.status === "available" || item.status === "expired") {
    // For when the file was deleted by hand or purged by retention.
    buttons.push(`<button data-action="retry-download" class="secondary">Re-download</button>`);
  }
  if (item.status === "failed" || item.status === "analyzing" || item.status === "submitted") {
    buttons.push(`<button data-action="recheck" class="secondary">Re-run check</button>`);
  }
  if (item.status === "rejected") {
    buttons.push(`<button data-action="approve">Approve anyway</button>`);
  }
  if (item.status === "rejected" || item.status === "approved") {
    buttons.push(`<button data-action="reopen" class="secondary">Back to queue</button>`);
  }
  if (item.status === "needs_review") {
    buttons.push(`<button data-action="approve">Approve</button>`);
    buttons.push(`<button data-action="reject" class="danger">Deny</button>`);
  }
  if (!["removed", "available", "expired"].includes(item.status)) {
    buttons.push(`<button data-action="remove" class="ghost">Remove</button>`);
  }
  return buttons.join("");
}

function requestCard(item, { showActions }) {
  const concerns = (item.ai_concerns || []).map(escapeHtml).join(", ");
  return `
    <div class="card" data-id="${item.id}" data-updated="${escapeHtml(item.updated_at)}">
      ${
        item.thumbnail_url
          ? `<img class="thumb" src="${escapeHtml(item.thumbnail_url)}" alt="" loading="lazy" />`
          : ""
      }
      <h3>${escapeHtml(item.title || item.youtube_url)}</h3>
      <div class="meta">
        ${escapeHtml(item.channel_name || "unknown channel")} · ${minutesLabel(item.duration_seconds)}
        · ${escapeHtml(item.classified_category || "?")} (${item.allowance_bucket || "?"})
        · <span title="${escapeHtml(item.created_at)}">${timeAgo(item.created_at)}</span>
      </div>
      <div>
        ${statusChip(item)}
        ${item.requested_by_name ? `<span class="chip kid">👤 ${escapeHtml(item.requested_by_name)}</span>` : ""}
        ${item.source === "subscription" ? `<span class="chip">subscription</span>` : ""}
        ${item.decision_source ? `<span class="chip">${item.decision_source}</span>` : ""}
        ${item.minutes_charged ? `<span class="chip">${item.minutes_charged} min charged</span>` : ""}
        ${item.ai_confidence != null ? `<span class="chip">AI ${(item.ai_confidence * 100).toFixed(0)}%</span>` : ""}
      </div>
      ${
        item.kid_note || item.appeal_count
          ? `<div class="kid-note"><span>${escapeHtml(item.requested_by_name || "Kid")} asked for another look</span>${
              item.kid_note ? `<p>“${escapeHtml(item.kid_note)}”</p>` : ""
            }</div>`
          : ""
      }
      ${item.ai_summary ? `<p class="hint">${escapeHtml(item.ai_summary)}</p>` : ""}
      ${
        (item.review_reasons || []).length
          ? `<div class="review-why"><span>Why review?</span><ul>${item.review_reasons
              .map((reason) => `<li>${escapeHtml(reason)}</li>`)
              .join("")}</ul></div>`
          : ""
      }
      ${concerns ? `<p class="hint">Concerns: ${concerns}</p>` : ""}
      ${item.denial_reason ? `<p class="hint">Reason: ${escapeHtml(item.denial_reason)}</p>` : ""}
      <details class="transcript" data-id="${item.id}">
        <summary>Transcript</summary>
        <pre class="transcript-body">Loading…</pre>
      </details>
      <details>
        <summary>Details</summary>
        <pre>${escapeHtml(JSON.stringify(item.hard_rule_results || {}, null, 2))}</pre>
        <p><a href="${escapeHtml(item.youtube_url)}" target="_blank" rel="noreferrer">Open on YouTube</a></p>
      </details>
      ${
        showActions
          ? `<div class="actions">
              <button data-action="approve">Approve</button>
              <button data-action="trust" class="secondary">Approve + trust channel</button>
              <button data-action="reject" class="danger">Deny</button>
            </div>`
          : `<div class="actions">${maintenanceButtons(item)}</div>`
      }
    </div>`;
}

const QUICK_DENY_REASONS = [
  "Not right now",
  "Too long for tonight",
  "Not a fit for you",
  "Let's talk about it first",
];

// Inline deny form: a quick-pick reason (or free text) the kid will see.
// Replaces the action row so nothing moves on the page.
function openDenyPanel(card, onConfirm) {
  const actions = card.querySelector(".actions");
  if (!actions || card.querySelector(".deny-panel")) return;
  actions.classList.add("hidden");
  const panel = htmlToElement(`
    <div class="deny-panel">
      <div class="quick">${QUICK_DENY_REASONS.map(
        (reason) => `<button type="button" class="qchip" data-reason="${escapeHtml(reason)}">${escapeHtml(reason)}</button>`
      ).join("")}</div>
      <input class="deny-reason" placeholder="Reason the kid will see (optional)" />
      <div class="actions">
        <button type="button" data-deny="confirm" class="danger">Deny</button>
        <button type="button" data-deny="cancel" class="ghost">Cancel</button>
      </div>
    </div>`);
  actions.after(panel);
  const input = panel.querySelector(".deny-reason");
  panel.querySelectorAll("[data-reason]").forEach((button) => {
    button.addEventListener("click", () => {
      input.value = button.dataset.reason;
      panel.querySelectorAll("[data-reason]").forEach((b) => b.classList.toggle("active", b === button));
    });
  });
  const close = () => {
    panel.remove();
    actions.classList.remove("hidden");
  };
  panel.querySelector("[data-deny='cancel']").addEventListener("click", close);
  panel.querySelector("[data-deny='confirm']").addEventListener("click", async () => {
    const confirm = panel.querySelector("[data-deny='confirm']");
    confirm.disabled = true;
    try {
      await onConfirm(input.value.trim() || null);
    } catch (err) {
      confirm.disabled = false;
      toast(err.message, true);
    }
  });
  input.focus({ preventScroll: true });
}

// Transcripts are fetched only when a parent opens the disclosure — they are
// far too large to ship with every list row.
function wireTranscripts(root) {
  const nodes = root.matches?.("details.transcript") ? [root] : [...root.querySelectorAll("details.transcript")];
  nodes.forEach((details) => {
    if (details.dataset.wired) return;
    details.dataset.wired = "1";
    details.addEventListener(
      "toggle",
      async () => {
        if (!details.open || details.dataset.loaded) return;
        details.dataset.loaded = "1";
        const body = details.querySelector(".transcript-body");
        try {
          const data = await get(`/api/youtube-requests/${details.dataset.id}/transcript`);
          const text = (data.transcript_text || "").trim();
          body.textContent = text || "No transcript was available for this video.";
          if (!text && data.description) body.textContent += `\n\nDescription:\n${data.description.trim()}`;
        } catch (err) {
          body.textContent = err.message;
          delete details.dataset.loaded;
        }
      },
      { passive: true }
    );
  });
}

const ACTION_MESSAGES = {
  approve: "Approved — download queued",
  trust: "Approved — download queued",
  reject: "Denied",
  "retry-download": "Download re-queued",
  recheck: "Re-checking the video",
  remove: "Removed — it can be requested again",
  reopen: "Back in the review queue",
};

async function runAction(id, action, body) {
  if (action === "approve") return post(`/api/youtube-requests/${id}/approve`, {});
  if (action === "trust") return post(`/api/youtube-requests/${id}/trust-channel`);
  if (action === "reject") return post(`/api/youtube-requests/${id}/reject`, body || {});
  if (action === "retry-download") return post(`/api/youtube-requests/${id}/retry-download`);
  if (action === "recheck") return post(`/api/youtube-requests/${id}/retry`);
  if (action === "remove") return post(`/api/youtube-requests/${id}/remove`);
  if (action === "reopen") return post(`/api/youtube-requests/${id}/reopen`);
  throw new Error(`Unknown action ${action}`);
}

// `onDone(card, action, updatedItem)` decides what happens to the card
// afterwards (leave the queue, or refresh in place) so the page never
// re-renders wholesale and the parent's scroll position is preserved.
function wireRequestActions(root, onDone) {
  const cards = root.matches?.(".card") ? [root] : [...root.querySelectorAll(".card")];
  const buttons = [];
  for (const card of cards) {
    if (card.dataset.wired) continue;
    card.dataset.wired = "1";
    wireTranscripts(card);
    buttons.push(...card.querySelectorAll(".actions [data-action]"));
  }
  buttons.forEach((button) => {
    button.addEventListener("click", async () => {
      const card = button.closest(".card");
      const id = card.dataset.id;
      const action = button.dataset.action;

      const undo = (updated) =>
        ["approve", "trust", "reject"].includes(action) && updated?.status !== "downloading"
          ? { label: "Undo", run: () => undoDecision(id) }
          : null;

      if (action === "reject") {
        openDenyPanel(card, async (reason) => {
          const updated = await runAction(id, "reject", { reason });
          toast(reason ? `Denied — "${reason}"` : "Denied", false, undo(updated));
          onDone(card, action, updated);
        });
        return;
      }

      card.querySelectorAll(".actions button").forEach((b) => (b.disabled = true));
      try {
        const updated = await runAction(id, action);
        toast(ACTION_MESSAGES[action] || "Done", false, undo(updated));
        onDone(card, action, updated);
      } catch (err) {
        card.querySelectorAll(".actions button").forEach((b) => (b.disabled = false));
        toast(err.message, true);
      }
    });
  });
}

async function undoDecision(id) {
  await post(`/api/youtube-requests/${id}/reopen`);
  toast("Back in the review queue");
  if (activeTab === "review") renderReview({ silent: true });
  else if (activeTab === "history") renderHistory({ silent: true });
}

// Newest requests go on top, so a background refresh can add cards above what
// the parent is reading. Hold the first card on screen where it is, unless they
// are at the top, where seeing the new one arrive is the point.
function keepPlace(listEl, update) {
  const anchor =
    window.scrollY > 0
      ? [...listEl.querySelectorAll(".card[data-id]")].find((card) => card.getBoundingClientRect().bottom > 0)
      : null;
  const id = anchor?.dataset.id;
  const top = anchor?.getBoundingClientRect().top;
  update();
  // The refresh may have swapped the card for a re-rendered one, or dropped it.
  const same = id && [...listEl.querySelectorAll(".card[data-id]")].find((card) => card.dataset.id === id);
  if (!same) return;
  const moved = same.getBoundingClientRect().top - top;
  if (moved) window.scrollBy({ top: moved, behavior: "instant" });
}

// Reconcile a list of cards with fresh items: drop what's gone, add what's
// new, re-render only cards whose `updated_at` changed, and leave untouched
// anything the parent is mid-interaction with. No scroll jump.
function syncList(listEl, items, cardFn, emptyHtml) {
  const existing = new Map(
    [...listEl.querySelectorAll(".card[data-id]")].map((card) => [card.dataset.id, card])
  );
  const wanted = new Set(items.map((item) => item.id));
  for (const [id, card] of existing) {
    if (!wanted.has(id) && !card.classList.contains("leaving")) card.remove();
  }
  // Anything that isn't a card (loading/empty placeholders, the count line)
  // is rebuilt below.
  [...listEl.children].filter((node) => !node.classList.contains("card")).forEach((node) => node.remove());

  let previous = null;
  for (const item of items) {
    const card = existing.get(item.id);
    const busy = card && (card.querySelector(".deny-panel") || card.querySelector("details[open]"));
    if (card && (card.dataset.updated === item.updated_at || busy)) {
      previous = card;
      continue;
    }
    const fresh = htmlToElement(cardFn(item));
    if (card) card.replaceWith(fresh);
    else if (previous) previous.after(fresh);
    else listEl.prepend(fresh);
    previous = fresh;
  }
  if (!items.length) listEl.innerHTML = emptyHtml;
  return listEl;
}

function showEmptyIfNeeded(listEl, emptyHtml) {
  if (!listEl.querySelector(".card")) listEl.innerHTML = emptyHtml;
}

// ---------- Review ----------

const REVIEW_EMPTY = `<div class="panel"><div class="empty">Nothing waiting for review 🎉</div></div>`;

async function renderReview({ silent = false } = {}) {
  const pane = $("#tab-review");
  let list = pane.querySelector("#reviewList");
  if (!list || !silent) {
    await loadKids();
    pane.innerHTML = `${filterBar("review")}<div id="reviewList"><div class="empty">Loading…</div></div>`;
    list = pane.querySelector("#reviewList");
    wireFilterBar(pane, () => renderReview({ silent: true }));
  }
  try {
    // Fetch everything so the tab badge reflects the whole household, then
    // narrow to the selected kid for display.
    const all = await get("/api/youtube-requests/pending");
    setBadge(all.length);
    const items = filters.kid ? all.filter((item) => item.requested_by_child_id === filters.kid) : all;
    const emptyHtml = filters.kid
      ? `<div class="panel"><div class="empty">Nothing waiting for ${escapeHtml(kidName(filters.kid))} 🎉</div></div>`
      : REVIEW_EMPTY;
    keepPlace(list, () => {
      syncList(list, items, (item) => requestCard(item, { showActions: true }), emptyHtml);
      if (items.length) list.prepend(htmlToElement(filterSummary(items.length, all.length, "waiting")));
    });
    wireRequestActions(list, (card) => {
      // Approve / trust / deny all move the item out of the queue.
      leaveCard(card, () => showEmptyIfNeeded(list, emptyHtml));
      const remaining = Math.max(0, (Number($("#reviewBadge").textContent) || 1) - 1);
      setBadge(remaining);
      const meta = list.querySelector(".listmeta");
      if (meta) {
        const shown = list.querySelectorAll(".card:not(.leaving)").length;
        meta.replaceWith(htmlToElement(filterSummary(shown, remaining, "waiting")) || "");
      }
    });
  } catch (err) {
    if (!silent) list.innerHTML = `<div class="panel"><div class="empty">${escapeHtml(err.message)}</div></div>`;
  }
}

// ---------- History ----------

function historyQuery() {
  const params = new URLSearchParams({ days: String(filters.days || 7), limit: "200" });
  if (filters.kid) params.set("child_id", filters.kid);
  if (filters.status) params.set("status", filters.status);
  return `/api/youtube-requests/history?${params}`;
}

async function renderHistory({ silent = false } = {}) {
  const pane = $("#tab-history");
  let list = pane.querySelector("#historyList");
  if (!list || !silent) {
    await loadKids();
    pane.innerHTML = `${filterBar("history")}<div id="historyList"><div class="empty">Loading…</div></div>`;
    list = pane.querySelector("#historyList");
    wireFilterBar(pane, () => {
      list.innerHTML = `<div class="empty">Loading…</div>`;
      renderHistory({ silent: true });
    });
  }
  try {
    const items = await get(historyQuery());
    const range = HISTORY_RANGES.find(([value]) => value === Number(filters.days));
    const emptyHtml = `<div class="panel"><div class="empty">No matching requests in the last ${
      range ? range[1].toLowerCase() : `${filters.days} days`
    }.</div></div>`;
    keepPlace(list, () => {
      syncList(list, items, (item) => requestCard(item, { showActions: false }), emptyHtml);
      if (items.length) list.prepend(htmlToElement(filterSummary(items.length, items.length, "requests")));
    });
    const onHistoryDone = (card, action, updated) => {
      if (action === "remove") {
        leaveCard(card, () => showEmptyIfNeeded(list, emptyHtml));
        return;
      }
      // Swap just this card for its new state; the rest of the page stays put.
      const fresh = htmlToElement(requestCard(updated, { showActions: false }));
      card.replaceWith(fresh);
      wireRequestActions(fresh, onHistoryDone);
    };
    wireRequestActions(list, onHistoryDone);
  } catch (err) {
    if (!silent) list.innerHTML = `<div class="panel"><div class="empty">${escapeHtml(err.message)}</div></div>`;
  }
}

// ---------- Kids ----------

async function renderKids() {
  const pane = $("#tab-kids");
  pane.innerHTML = `<div class="empty">Loading…</div>`;
  try {
    const kids = await loadKids(true);
    // The household default is an admin setting; other parents just don't see it.
    let purgeDays = null;
    try {
      const rows = await get("/api/settings");
      purgeDays = rows.find((row) => row.key === "video_retention_days")?.value ?? null;
    } catch {
      /* not an admin */
    }
    const purgePanel =
      purgeDays == null
        ? ""
        : `
      <div class="panel">
        <h2>Video purge</h2>
        <div class="row">
          <label>Delete videos after (days)
            <input type="number" id="purgeDays" min="0" max="3650" inputmode="numeric" value="${purgeDays}" />
          </label>
          <button id="savePurgeBtn">Save</button>
        </div>
        <p class="hint">For every kid without their own number below. 0 never deletes. Files past the limit
          are deleted within the hour; history stays.</p>
      </div>`;
    const addPanel = `
      <div class="panel">
        <h2>Add a kid</h2>
        <div class="row">
          <label>Name <input id="newKidName" placeholder="Alice" autocomplete="off" /></label>
          <button id="addKidBtn">Add</button>
        </div>
        <p class="hint">They pick their name in the kid portal; no password needed.</p>
      </div>`;
    const cards = await Promise.all(
      kids.map(async (kid) => {
        let budget = null;
        try {
          budget = await get(`/api/children/${kid.id}/budget`);
        } catch {
          /* budget endpoint may 404 if child was deleted mid-flight */
        }
        const pct = budget && budget.weekly_minutes ? Math.min(100, Math.round((budget.used_minutes / budget.weekly_minutes) * 100)) : 0;
        return `
          <div class="card" data-id="${kid.id}">
            <h3>${escapeHtml(kid.display_name)}</h3>
            ${
              budget
                ? `<div class="meta">Fun-video budget: ${budget.used_minutes}/${budget.weekly_minutes} min used
                   (${budget.remaining_minutes} left this week)</div>
                   <div class="meter" aria-hidden="true"><span style="width:${pct}%"></span></div>`
                : ""
            }
            <div class="row">
              <label>Weekly fun minutes
                <input type="number" class="budget-input" value="${budget ? budget.weekly_minutes : 120}" min="0" />
              </label>
              <label>Requests per day
                <input type="number" class="limit-input" min="0"
                  value="${kid.daily_request_limit ?? ""}" placeholder="default" />
              </label>
            </div>
            <div class="row">
              <label>Delete videos after (days)
                <input type="number" class="purge-input" min="0" max="3650" inputmode="numeric"
                  value="${kid.video_retention_days ?? ""}"
                  placeholder="${purgeDays == null ? "default" : `default (${purgeDays || "never"})`}" />
              </label>
              <button data-action="save-kid" class="secondary">Save</button>
            </div>
            <p class="hint">Leave "requests per day" or "delete videos" empty to use the household default.
              0 days never deletes.</p>
            <div class="actions">
              <button data-action="view-history" class="ghost">View ${escapeHtml(kid.display_name)}'s history</button>
              <button data-action="rename-kid" class="ghost">Rename</button>
              <button data-action="deactivate-kid" class="ghost">Remove</button>
            </div>
          </div>`;
      })
    );
    pane.innerHTML =
      purgePanel +
      addPanel +
      (cards.length ? cards.join("") : `<div class="panel"><div class="empty">No kids yet — add one above.</div></div>`);

    $("#savePurgeBtn")?.addEventListener("click", async () => {
      const days = $("#purgeDays").value.trim();
      if (days === "") return toast("Enter a number of days, or 0 to never delete", true);
      try {
        await put("/api/settings", { values: { video_retention_days: days } });
        toast(Number(days) ? `Videos are deleted after ${days} days` : "Purge is off");
        renderKids();
      } catch (err) {
        toast(err.message, true);
      }
    });

    $("#addKidBtn").addEventListener("click", async () => {
      const name = $("#newKidName").value.trim();
      if (!name) return toast("Name required", true);
      try {
        await post("/api/admin/children", { display_name: name });
        toast(`Added ${name}`);
        renderKids();
      } catch (err) {
        toast(err.message, true);
      }
    });

    pane.querySelectorAll("[data-action='rename-kid']").forEach((button) => {
      button.addEventListener("click", async () => {
        const card = button.closest(".card");
        const current = card.querySelector("h3").textContent;
        const name = window.prompt("New name", current);
        if (!name || name.trim() === current) return;
        try {
          await api(`/api/admin/children/${card.dataset.id}`, {
            method: "PATCH",
            body: JSON.stringify({ display_name: name.trim() }),
          });
          toast("Renamed");
          renderKids();
        } catch (err) {
          toast(err.message, true);
        }
      });
    });

    pane.querySelectorAll("[data-action='deactivate-kid']").forEach((button) => {
      button.addEventListener("click", async () => {
        const card = button.closest(".card");
        const name = card.querySelector("h3").textContent;
        if (!window.confirm(`Remove ${name} from the kid portal? Their history is kept.`)) return;
        try {
          await api(`/api/admin/children/${card.dataset.id}`, {
            method: "PATCH",
            body: JSON.stringify({ is_active: false }),
          });
          toast(`Removed ${name}`);
          renderKids();
        } catch (err) {
          toast(err.message, true);
        }
      });
    });

    pane.querySelectorAll("[data-action='save-kid']").forEach((button) => {
      button.addEventListener("click", async () => {
        const card = button.closest(".card");
        const id = card.dataset.id;
        try {
          const minutes = Number(card.querySelector(".budget-input").value);
          await put(`/api/children/${id}/budget`, { weekly_minutes: minutes });
          const rawLimit = card.querySelector(".limit-input").value.trim();
          await put(`/api/children/${id}/request-limit`, {
            daily_request_limit: rawLimit === "" ? null : Number(rawLimit),
          });
          const rawPurge = card.querySelector(".purge-input").value.trim();
          await put(`/api/children/${id}/retention`, {
            video_retention_days: rawPurge === "" ? null : Number(rawPurge),
          });
          toast("Saved");
          renderKids();
        } catch (err) {
          toast(err.message, true);
        }
      });
    });

    pane.querySelectorAll("[data-action='view-history']").forEach((button) => {
      button.addEventListener("click", () => {
        filters.kid = button.closest(".card").dataset.id;
        saveFilters();
        document.querySelector(".tab[data-tab='history']").click();
      });
    });
  } catch (err) {
    pane.innerHTML = `<div class="panel"><div class="empty">${escapeHtml(err.message)}</div></div>`;
  }
}

// ---------- Channels ----------

async function renderChannels() {
  const pane = $("#tab-channels");
  pane.innerHTML = `<div class="empty">Loading…</div>`;
  try {
    await loadKids();
    const rules = await get("/api/channel-rules");
    const kidOptions = (kidsCache || [])
      .map((kid) => `<option value="${kid.id}">${escapeHtml(kid.display_name)}</option>`)
      .join("");
    const rows = rules
      .map(
        (rule) => `
        <div class="card" data-id="${rule.id}">
          <h3>${escapeHtml(rule.channel_name)}</h3>
          <div>
            <span class="chip ${rule.status === "trusted" ? "ok" : "bad"}">${rule.status}</span>
            ${
              rule.subscribed
                ? `<span class="chip">subscribed${
                    rule.subscribed_child_id ? ` → ${escapeHtml(kidName(rule.subscribed_child_id) || "?")}` : ""
                  }</span>`
                : ""
            }
            ${rule.channel_id ? "" : `<span class="chip warn" title="Added by name only — trust it from a request to capture the channel id">name only</span>`}
          </div>
          <div class="actions">
            ${
              rule.status === "trusted" && rule.subscribed
                ? `<button data-action="toggle-sub" class="secondary">Unsubscribe</button>`
                : ""
            }
            ${
              rule.status === "trusted" && !rule.subscribed
                ? `<label class="inline">Subscribe for
                    <select class="sub-kid"><option value="">first kid (default)</option>${kidOptions}</select>
                  </label>
                  <button data-action="toggle-sub" class="secondary" ${rule.channel_id ? "" : "disabled"}>Subscribe</button>`
                : ""
            }
            <button data-action="delete" class="ghost">Remove</button>
          </div>
        </div>`
      )
      .join("");

    pane.innerHTML = `
      <div class="panel">
        <h2>Add channel rule</h2>
        <label>Channel name <input id="newChannelName" placeholder="Khan Academy" /></label>
        <div class="row">
          <label>Status
            <select id="newChannelStatus">
              <option value="trusted">trusted</option>
              <option value="blocked">blocked</option>
            </select>
          </label>
          <button id="addChannelBtn">Add</button>
        </div>
        <p class="hint">Videos from a trusted channel are approved automatically, whatever their length or
          category, and don't use fun minutes. Only what's listed under Settings → Screening policy →
          "What still blocks a trusted channel" stops them.</p>
        <p class="hint">Tip: "Approve + trust channel" on a review card is the most reliable way to trust a channel — it records the channel id, which subscriptions need.</p>
      </div>
      ${rows || `<div class="panel"><div class="empty">No channel rules yet.</div></div>`}`;

    $("#addChannelBtn").addEventListener("click", async () => {
      const name = $("#newChannelName").value.trim();
      if (!name) return toast("Channel name required", true);
      try {
        await post("/api/channel-rules", { channel_name: name, status: $("#newChannelStatus").value });
        toast("Saved");
        renderChannels();
      } catch (err) {
        toast(err.message, true);
      }
    });

    pane.querySelectorAll(".card [data-action]").forEach((button) => {
      button.addEventListener("click", async () => {
        const card = button.closest(".card");
        const id = card.dataset.id;
        const rule = rules.find((r) => r.id === id);
        try {
          if (button.dataset.action === "delete") {
            await del(`/api/channel-rules/${id}`);
            toast("Removed");
          } else {
            const select = card.querySelector(".sub-kid");
            await post("/api/channel-rules", {
              channel_name: rule.channel_name,
              channel_id: rule.channel_id,
              status: rule.status,
              subscribed: !rule.subscribed,
              subscribed_child_id: !rule.subscribed && select && select.value ? select.value : undefined,
            });
            toast(rule.subscribed ? "Unsubscribed" : "Subscribed");
          }
          renderChannels();
        } catch (err) {
          toast(err.message, true);
        }
      });
    });
  } catch (err) {
    pane.innerHTML = `<div class="panel"><div class="empty">${escapeHtml(err.message)}</div></div>`;
  }
}

// ---------- Digest ----------

function digestCard(digest) {
  const payload = digest.payload || {};
  const budgets = (payload.budgets || [])
    .map((b) => `<li>${escapeHtml(b.child)}: ${b.used_minutes}/${b.weekly_minutes} fun minutes</li>`)
    .join("");
  const channels = (payload.top_channels || [])
    .map((c) => `<li>${escapeHtml(c.channel)} (${c.count})</li>`)
    .join("");
  const denials = (payload.denials || [])
    .map((d) => `<li>${escapeHtml(d.title)} — ${escapeHtml(d.reason || "")}</li>`)
    .join("");
  const start = new Date(digest.week_start).toLocaleDateString();
  const end = new Date(digest.week_end).toLocaleDateString();
  return `
    <div class="card">
      <h3>Week ${start} – ${end}</h3>
      <p>${escapeHtml(payload.summary_line || "")}</p>
      ${budgets ? `<h4>Budgets</h4><ul>${budgets}</ul>` : ""}
      ${channels ? `<h4>Top channels</h4><ul>${channels}</ul>` : ""}
      ${denials ? `<h4>Denials</h4><ul>${denials}</ul>` : ""}
    </div>`;
}

async function renderDigest() {
  const pane = $("#tab-digest");
  pane.innerHTML = `<div class="empty">Loading…</div>`;
  try {
    const digests = await get("/api/digests?limit=8");
    pane.innerHTML = `
      <div class="panel">
        <button id="generateDigestBtn" class="secondary">Generate digest now</button>
      </div>
      ${digests.length ? digests.map(digestCard).join("") : `<div class="panel"><div class="empty">No digest yet — one is generated every week automatically.</div></div>`}`;
    $("#generateDigestBtn").addEventListener("click", async () => {
      try {
        await post("/api/digests/generate");
        toast("Digest generated");
        renderDigest();
      } catch (err) {
        toast(err.message, true);
      }
    });
  } catch (err) {
    pane.innerHTML = `<div class="panel"><div class="empty">${escapeHtml(err.message)}</div></div>`;
  }
}

// ---------- Push notifications ----------

function urlBase64ToUint8Array(base64String) {
  const padding = "=".repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
  const raw = atob(base64);
  return Uint8Array.from([...raw].map((char) => char.charCodeAt(0)));
}

function tokenReveal(parent, token) {
  return `
    <div class="token-reveal">
      <p><strong>${escapeHtml(parent.name)}</strong> can sign in with this token. It is shown once — send it to them now.</p>
      <code>${escapeHtml(token)}</code>
      <div class="actions">
        <button type="button" data-copy="${escapeHtml(token)}" class="secondary">Copy</button>
        <button type="button" data-share="${escapeHtml(token)}" class="secondary">Share…</button>
        <button type="button" data-dismiss class="ghost">Done</button>
      </div>
    </div>`;
}

function wireTokenReveal(container) {
  container.querySelector("[data-copy]")?.addEventListener("click", async (event) => {
    try {
      await navigator.clipboard.writeText(event.currentTarget.dataset.copy);
      toast("Copied");
    } catch {
      toast("Copy failed — long-press the token instead", true);
    }
  });
  const share = container.querySelector("[data-share]");
  if (share && !navigator.share) share.remove();
  share?.addEventListener("click", (event) => {
    const url = `${location.origin}/parent/`;
    navigator.share({ title: "Greenlight parent app", text: `Sign in at ${url} with this token:\n${event.currentTarget.dataset.share}` }).catch(() => {});
  });
  container.querySelector("[data-dismiss]")?.addEventListener("click", () => renderParents());
}

async function renderParents() {
  const panel = $("#parentsPanel");
  let me;
  try {
    me = await get("/api/me");
  } catch (err) {
    panel.innerHTML = `<h2>Parents</h2><div class="empty">${escapeHtml(err.message)}</div>`;
    return;
  }
  const mine = `
    <div class="card" data-id="${me.id}">
      <h3>${escapeHtml(me.name)} <span class="chip kid">you</span>${me.is_admin ? `<span class="chip">admin</span>` : ""}</h3>
      <div class="meta">${escapeHtml(me.email)} · ${me.device_count} push device${me.device_count === 1 ? "" : "s"}</div>
      <div class="actions"><button data-action="rotate" class="secondary">Get a new token</button></div>
      <p class="hint">A new token signs this account out everywhere — you'll sign back in with it.</p>
    </div>`;
  if (!me.is_admin) {
    panel.innerHTML = `<h2>Parents</h2>${mine}`;
    wireParentActions(panel);
    return;
  }
  const parents = await get("/api/parents");
  const others = parents
    .filter((p) => !p.is_me)
    .map(
      (p) => `
      <div class="card" data-id="${p.id}">
        <h3>${escapeHtml(p.name)}${p.is_admin ? ` <span class="chip">admin</span>` : ""}</h3>
        <div class="meta">${escapeHtml(p.email)} · ${p.device_count} push device${p.device_count === 1 ? "" : "s"}</div>
        <div class="actions">
          <button data-action="rotate" class="secondary">New token</button>
          <button data-action="remove-parent" class="ghost">Remove</button>
        </div>
      </div>`
    )
    .join("");
  panel.innerHTML = `
    <h2>Parents</h2>
    ${mine}
    ${others}
    <div class="card">
      <h3>Invite a parent</h3>
      <label>Name <input id="newParentName" placeholder="Sam" autocomplete="off" /></label>
      <label>Email <input id="newParentEmail" type="email" placeholder="sam@example.com" autocomplete="off" /></label>
      <label class="check"><input id="newParentAdmin" type="checkbox" /> Can manage parents and kids (admin)</label>
      <button id="addParentBtn">Create sign-in token</button>
      <div id="parentTokenOut"></div>
    </div>`;
  wireParentActions(panel);
  $("#addParentBtn").addEventListener("click", async () => {
    const name = $("#newParentName").value.trim();
    const email = $("#newParentEmail").value.trim();
    if (!name || !email) return toast("Name and email required", true);
    try {
      const created = await post("/api/parents", { name, email, is_admin: $("#newParentAdmin").checked });
      const out = $("#parentTokenOut");
      out.innerHTML = tokenReveal(created, created.token);
      wireTokenReveal(out);
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function wireParentActions(panel) {
  panel.querySelectorAll("[data-action='rotate']").forEach((button) => {
    button.addEventListener("click", async () => {
      const card = button.closest(".card");
      const name = card.querySelector("h3").firstChild.textContent.trim();
      if (!window.confirm(`Issue a new token for ${name}? Their current token stops working immediately.`)) return;
      try {
        const rotated = await post(`/api/parents/${card.dataset.id}/rotate-token`);
        if (rotated.is_me) {
          // Our own token just changed: adopt it so this device stays signed in.
          token = rotated.token;
          localStorage.setItem(TOKEN_KEY, token);
        }
        const out = document.createElement("div");
        out.innerHTML = tokenReveal(rotated, rotated.token);
        card.append(out);
        wireTokenReveal(out);
      } catch (err) {
        toast(err.message, true);
      }
    });
  });
  panel.querySelectorAll("[data-action='remove-parent']").forEach((button) => {
    button.addEventListener("click", async () => {
      const card = button.closest(".card");
      const name = card.querySelector("h3").firstChild.textContent.trim();
      if (!window.confirm(`Remove ${name}? They will be signed out and lose access.`)) return;
      try {
        await del(`/api/parents/${card.dataset.id}`);
        toast(`Removed ${name}`);
        renderParents();
      } catch (err) {
        toast(err.message, true);
      }
    });
  });
}

// ---------- System health ----------

function dot(state) {
  const cls = state === true ? "ok" : state === false ? "bad" : "off";
  return `<span class="dot ${cls}" aria-hidden="true"></span>`;
}

function healthRow(state, label, detail) {
  return `<div class="hrow">${dot(state)}<div><div class="hlabel">${label}</div>${
    detail ? `<div class="hdetail">${detail}</div>` : ""
  }</div></div>`;
}

function renderHealth(report, me) {
  const c = report.checks;
  const a = report.activity;
  const r = report.release || {};
  const y = c.ytdlp || {};
  const worker = (c.redis && c.redis.worker) || { ok: false, count: 0 };
  const plexDetail = !c.plex.configured && c.plex.ok == null
    ? "Not configured — set it up below"
    : c.plex.ok
      ? `${escapeHtml(c.plex.name || "Plex")} ${escapeHtml(c.plex.version || "")}${
          c.plex.library ? ` · library “${escapeHtml(c.plex.library.title)}”` : c.plex.library_missing ? " · <b>library id not found</b>" : ""
        }`
      : escapeHtml(c.plex.error || "unreachable");
  const releaseDetail = !r.enabled
    ? "Update check is off"
    : r.update_available
      ? `<a href="${escapeHtml(r.url || "#")}" target="_blank" rel="noreferrer">v${escapeHtml(r.latest)} is available</a>`
      : r.latest
        ? "Up to date"
        : r.error ? escapeHtml(r.error) : "No releases published yet";
  const ytdlpDetail = y.restart_pending
    ? `${escapeHtml(y.current)} installed — services restart within a minute`
    : y.update_available
      ? `${escapeHtml(y.current || "?")} · ${escapeHtml(y.latest)} available${y.auto_update ? " (auto-updates daily)" : ""}`
      : `${escapeHtml(y.current || y.loaded || "?")} · up to date`;
  const lastFail = a.last_failure
    ? `<div class="hdetail">Last failure: ${escapeHtml(a.last_failure.title)} — ${escapeHtml(a.last_failure.error)}</div>`
    : "";
  return `
    <h2>System <span class="chip">v${escapeHtml(report.version)}</span></h2>
    <div class="hgrid">
      ${healthRow(c.database.ok, "Database", c.database.error ? escapeHtml(c.database.error) : "")}
      ${healthRow(c.redis.ok, "Queue", c.redis.ok ? `${c.redis.queued} queued · ${c.redis.running} running · ${c.redis.failed_jobs} failed jobs` : escapeHtml(c.redis.error || ""))}
      ${healthRow(worker.ok, "Download worker", worker.count ? `${worker.count} online · heartbeat ${timeAgo(worker.last_heartbeat)}` : "not running")}
      ${healthRow(c.scheduler.ok, "Scheduler", c.scheduler.last_tick ? `last tick ${timeAgo(c.scheduler.last_tick)}` : "never ran")}
      ${healthRow(c.plex.ok, "Plex", plexDetail)}
      ${healthRow(c.disk.ok, "Disk", c.disk.error ? escapeHtml(c.disk.error) : `${c.disk.free_gb} GB free of ${c.disk.total_gb} GB at ${escapeHtml(c.disk.path)}`)}
      ${healthRow(c.ai.enabled ? true : null, "AI screening", c.ai.enabled ? `${escapeHtml(c.ai.provider)} · ${escapeHtml(c.ai.model)}` : "off — every request waits for a parent")}
      ${healthRow(y.update_available ? null : true, "yt-dlp", ytdlpDetail)}
      ${healthRow(r.update_available ? null : r.enabled ? true : null, "Greenlight", releaseDetail)}
    </div>
    <div class="hstats">
      <div><b>${a.pending_review}</b><span>waiting</span></div>
      <div><b>${a.downloading}</b><span>downloading</span></div>
      <div><b>${a.available}</b><span>on Plex</span></div>
      <div><b>${a.failed_7d}</b><span>failed (7d)</span></div>
    </div>
    <div class="hdetail">Last download ${a.last_download_at ? timeAgo(a.last_download_at) : "never"} · up ${Math.round(report.uptime_seconds / 60)} min</div>
    ${lastFail}
    ${
      me && me.is_admin
        ? `<div class="actions">
            ${y.update_available && !y.restart_pending ? `<button data-action="ytdlp-update">Update yt-dlp now</button>` : ""}
            <button data-action="check-updates" class="secondary">Check for updates</button>
            <button data-action="refresh-health" class="ghost">Refresh</button>
          </div>`
        : `<div class="actions"><button data-action="refresh-health" class="ghost">Refresh</button></div>`
    }`;
}

async function renderSystem(me) {
  const panel = $("#systemPanel");
  try {
    const report = await get("/api/system/health");
    panel.innerHTML = renderHealth(report, me);
  } catch (err) {
    panel.innerHTML = `<h2>System</h2><div class="empty">${escapeHtml(err.message)}</div>`;
    return;
  }
  panel.querySelector("[data-action='refresh-health']")?.addEventListener("click", () => renderSystem(me));
  panel.querySelector("[data-action='check-updates']")?.addEventListener("click", async (event) => {
    event.currentTarget.disabled = true;
    try {
      await post("/api/system/check-updates");
      toast("Checked");
    } catch (err) {
      toast(err.message, true);
    }
    renderSystem(me);
  });
  panel.querySelector("[data-action='ytdlp-update']")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    button.textContent = "Updating… (up to a few minutes)";
    try {
      const result = await post("/api/system/ytdlp/update");
      if (result.ok) toast(`yt-dlp ${result.version} installed — services restart shortly`);
      else toast(result.error || "Update failed", true);
    } catch (err) {
      toast(err.message, true);
    }
    renderSystem(me);
  });
}

// ---------- Runtime settings ----------

const CONFIG_GROUPS = [
  ["plex", "Plex", "Where approved videos go. Save the URL and token, then pick the library."],
  ["ai", "AI screening", "Optional. Without a key every request waits for a parent."],
  ["household", "Household", ""],
  ["screening", "Screening policy", "What auto-approves and what always needs you."],
  ["housekeeping", "Housekeeping", ""],
  ["updates", "Updates", ""],
];

function settingField(row) {
  const id = `set-${row.key}`;
  const reset = row.source === "app"
    ? ` <button type="button" class="linkish" data-reset="${row.key}" title="Back to the value in backend/.env">reset</button>`
    : "";
  let input;
  if (row.type === "bool") {
    input = `<label class="check"><input type="checkbox" id="${id}" data-key="${row.key}" data-initial="${row.value ? "true" : "false"}" ${row.value ? "checked" : ""} /> ${escapeHtml(row.label)}${reset}</label>`;
    return `<div class="field">${input}${row.help ? `<p class="hint">${escapeHtml(row.help)}</p>` : ""}</div>`;
  }
  if (row.type === "choice") {
    input = `<select id="${id}" data-key="${row.key}" data-initial="${escapeHtml(row.value)}">${row.choices
      .map((c) => `<option value="${escapeHtml(c)}" ${c === row.value ? "selected" : ""}>${escapeHtml(c)}</option>`)
      .join("")}</select>`;
  } else if (row.type === "text") {
    input = `<textarea id="${id}" data-key="${row.key}" data-initial="${escapeHtml(row.value)}" rows="3">${escapeHtml(row.value)}</textarea>`;
  } else if (row.type === "int" || row.type === "float") {
    input = `<input id="${id}" data-key="${row.key}" data-initial="${escapeHtml(row.value)}" type="number" inputmode="decimal" value="${escapeHtml(row.value)}" ${
      row.min != null ? `min="${row.min}"` : ""
    } ${row.max != null ? `max="${row.max}"` : ""} step="${row.type === "float" ? "0.05" : "1"}" />`;
  } else {
    input = `<input id="${id}" data-key="${row.key}" data-initial="${escapeHtml(row.value)}" type="${row.secret ? "password" : "text"}" value="${escapeHtml(row.value)}" placeholder="${
      row.secret ? (row.is_set ? "saved" : "not set") : ""
    }" autocomplete="off" autocapitalize="off" spellcheck="false" />`;
  }
  return `<div class="field"><label for="${id}">${escapeHtml(row.label)}${reset}${input}</label>${
    row.help ? `<p class="hint">${escapeHtml(row.help)}</p>` : ""
  }</div>`;
}

function groupExtras(group) {
  if (group === "plex") {
    return `
      <div class="actions">
        <button type="button" data-plex="load" class="secondary">Load libraries</button>
      </div>
      <div class="plex-libs"></div>`;
  }
  if (group === "ai") {
    return `
      <div class="actions"><button type="button" data-ai="test" class="secondary">Test these settings</button></div>
      <div class="ai-result"></div>`;
  }
  return "";
}

function configPanel(group, title, blurb, rows, openByDefault) {
  const fields = rows.filter((r) => r.group === group).map(settingField).join("");
  const changed = rows.some((r) => r.group === group && r.source === "app");
  return `
    <details class="panel config" data-group="${group}" ${openByDefault ? "open" : ""}>
      <summary><h2>${title}${changed ? ` <span class="chip kid">customised</span>` : ""}</h2></summary>
      ${blurb ? `<p class="hint">${blurb}</p>` : ""}
      <form data-group="${group}">
        ${fields}
        ${groupExtras(group)}
        <div class="actions"><button type="submit">Save</button></div>
      </form>
    </details>`;
}

// All current values (for the AI test), or only the ones the parent changed
// (for Save, so untouched fields keep following .env).
function collectForm(form, { changedOnly = false } = {}) {
  const values = {};
  form.querySelectorAll("[data-key]").forEach((input) => {
    const value = input.type === "checkbox" ? input.checked : input.value;
    if (changedOnly && String(value) === input.dataset.initial) return;
    values[input.dataset.key] = value;
  });
  return values;
}

async function renderConfig(me) {
  const host = $("#configPanels");
  if (!me || !me.is_admin) {
    host.innerHTML = "";
    return;
  }
  let rows;
  try {
    rows = await get("/api/settings");
  } catch (err) {
    host.innerHTML = `<div class="panel"><div class="empty">${escapeHtml(err.message)}</div></div>`;
    return;
  }
  const openGroups = new Set([...host.querySelectorAll("details[open]")].map((d) => d.dataset.group));
  const plexUnset = !rows.find((r) => r.key === "plex_url").value;
  host.innerHTML = CONFIG_GROUPS.map(([group, title, blurb]) =>
    configPanel(group, title, blurb, rows, openGroups.size ? openGroups.has(group) : group === "plex" && plexUnset)
  ).join("");

  host.querySelectorAll("form[data-group]").forEach((form) => {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const button = form.querySelector("button[type=submit]");
      button.disabled = true;
      const values = collectForm(form, { changedOnly: true });
      if (!Object.keys(values).length) {
        button.disabled = false;
        return toast("Nothing changed");
      }
      try {
        await put("/api/settings", { values });
        toast("Saved — applies immediately");
        await renderConfig(me);
        renderSystem(me);
      } catch (err) {
        button.disabled = false;
        toast(err.message, true);
      }
    });
  });

  host.querySelectorAll("[data-reset]").forEach((button) => {
    button.addEventListener("click", async () => {
      try {
        await del(`/api/settings/${button.dataset.reset}`);
        toast("Back to the .env value");
        await renderConfig(me);
      } catch (err) {
        toast(err.message, true);
      }
    });
  });

  // Plex: test URL + token and pick the library from a list.
  host.querySelector("[data-plex='load']")?.addEventListener("click", async (event) => {
    const form = event.currentTarget.closest("form");
    const out = form.querySelector(".plex-libs");
    const url = form.querySelector("[data-key='plex_url']").value.trim();
    const token = form.querySelector("[data-key='plex_token']").value;
    out.innerHTML = `<div class="empty">Contacting Plex…</div>`;
    try {
      const params = new URLSearchParams();
      if (url) params.set("url", url);
      if (token) params.set("token", token);
      const data = await get(`/api/plex/libraries?${params}`);
      const current = form.querySelector("[data-key='plex_library_section_id']");
      out.innerHTML = `
        <p class="hint">Connected to <b>${escapeHtml(data.name || "Plex")}</b> ${escapeHtml(data.version || "")}. Pick the library that reads from <code>${escapeHtml(data.media_root)}</code>:</p>
        <div class="libs">${data.libraries
          .map(
            (lib) => `<button type="button" class="fchip ${lib.key === current.value ? "active" : ""}" data-lib="${escapeHtml(lib.key)}">
              ${escapeHtml(lib.title)} <small>#${escapeHtml(lib.key)}${lib.paths.length ? ` · ${escapeHtml(lib.paths[0])}` : ""}</small></button>`
          )
          .join("")}</div>`;
      out.querySelectorAll("[data-lib]").forEach((chip) => {
        chip.addEventListener("click", () => {
          current.value = chip.dataset.lib;
          out.querySelectorAll("[data-lib]").forEach((c) => c.classList.toggle("active", c === chip));
          toast("Library selected — remember to Save");
        });
      });
    } catch (err) {
      out.innerHTML = `<div class="empty bad">${escapeHtml(err.message)}</div>`;
    }
  });

  // AI: round-trip a canned sample through the provider.
  host.querySelector("[data-ai='test']")?.addEventListener("click", async (event) => {
    const form = event.currentTarget.closest("form");
    const out = form.querySelector(".ai-result");
    const v = collectForm(form);
    out.innerHTML = `<div class="empty">Screening a sample video…</div>`;
    try {
      const result = await post("/api/ai/test", {
        provider: v.ai_provider,
        model: v.ai_model,
        base_url: v.ai_base_url,
        api_key: v.ai_provider === "anthropic" ? v.anthropic_api_key : v.openai_api_key,
        command: v.ai_command,
      });
      out.innerHTML = result.ok
        ? `<div class="hrow">${dot(true)}<div><div class="hlabel">Working — ${escapeHtml(result.model)} answered in ${result.elapsed_ms} ms</div>
            <div class="hdetail">Sample classified as <b>${escapeHtml(result.category)}</b> / ${escapeHtml(result.safety_status)} at ${(result.confidence * 100).toFixed(0)}%: ${escapeHtml(result.summary)}</div></div></div>`
        : `<div class="hrow">${dot(false)}<div><div class="hlabel">Not working</div><div class="hdetail">${escapeHtml(result.error)}</div></div></div>`;
    } catch (err) {
      out.innerHTML = `<div class="empty bad">${escapeHtml(err.message)}</div>`;
    }
  });
}

// Per-parent switches; each one saves as soon as it's tapped.
async function renderNotifyChoices() {
  const host = $("#notifyChoices");
  let choices;
  try {
    choices = await get("/api/me/notifications");
  } catch (err) {
    host.innerHTML = `<p class="hint">${escapeHtml(err.message)}</p>`;
    return;
  }
  host.innerHTML = `<p class="hint">Notify me when:</p>${choices
    .map(
      (c) => `<label class="check"><input type="checkbox" data-notify="${escapeHtml(c.key)}" ${
        c.enabled ? "checked" : ""
      } /> ${escapeHtml(c.label)}</label>`
    )
    .join("")}<p class="hint">Only changes your own notifications, on all your devices.</p>`;
  host.querySelectorAll("[data-notify]").forEach((box) => {
    box.addEventListener("change", async () => {
      box.disabled = true;
      try {
        await put("/api/me/notifications", { enabled: { [box.dataset.notify]: box.checked } });
        toast(box.checked ? "Notification on" : "Notification off");
      } catch (err) {
        box.checked = !box.checked;
        toast(err.message, true);
      }
      box.disabled = false;
    });
  });
}

async function renderSettings() {
  let me = null;
  try {
    me = await get("/api/me");
  } catch {
    /* parents panel reports the error */
  }
  renderSystem(me);
  renderParents();
  renderConfig(me);
  renderNotifyChoices();
  const status = $("#pushStatus");
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
    status.textContent = "Push is not supported in this browser. On iOS, add this page to your Home Screen first.";
    return;
  }
  const registration = await navigator.serviceWorker.getRegistration();
  const subscription = registration ? await registration.pushManager.getSubscription() : null;
  status.textContent = subscription ? "Push notifications are enabled on this device." : "Push notifications are off.";
}

$("#enablePushBtn").addEventListener("click", async () => {
  try {
    if (!("serviceWorker" in navigator)) throw new Error("Service workers unsupported");
    const registration = await navigator.serviceWorker.register("./sw.js");
    await navigator.serviceWorker.ready;

    const permission = await Notification.requestPermission();
    if (permission !== "granted") throw new Error("Notification permission denied");

    const { public_key } = await get("/api/push/public-key");
    const subscription = await registration.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: urlBase64ToUint8Array(public_key),
    });
    const json = subscription.toJSON();
    await post("/api/push/subscribe", {
      endpoint: json.endpoint,
      keys: json.keys,
      device_label: navigator.userAgent.slice(0, 100),
    });
    toast("Push enabled");
    renderSettings();
  } catch (err) {
    toast(err.message, true);
  }
});

// ---------- Background refresh ----------

// Keep the queue current while the app is open (a kid may request something
// while you're already looking), without ever re-rendering the whole pane.
function refreshActiveTab() {
  if (!token || document.visibilityState !== "visible") return;
  if (activeTab === "review") renderReview({ silent: true });
  else if (activeTab === "history") renderHistory({ silent: true });
}

setInterval(refreshActiveTab, REFRESH_MS);
document.addEventListener("visibilitychange", refreshActiveTab);

// A push notification tapped while the app is already open: jump to Review.
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.addEventListener("message", (event) => {
    if (event.data && event.data.type === "open-review") {
      document.querySelector(".tab[data-tab='review']").click();
    }
  });
}

// ---------- Boot ----------

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("./sw.js").catch(() => {});
}

if (token) {
  setLoggedIn(true);
  renderReview();
} else {
  setLoggedIn(false);
}
