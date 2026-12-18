/* EventSync Frontend: Theme Toggle, Sidebar Hide/Show, Resilient Live SSE Sync, Countdowns, and Kiosk */

(function () {
  "use strict";

  const THEME_KEY = "eventsync_theme_mode";
  const SIDEBAR_KEY = "eventsync_sidebar_hidden";
  const KIOSK_LABEL_KEY = "eventsync_kiosk_label";
  const KIOSK_BEEP_KEY = "eventsync_kiosk_beep";
  const LIVE_BUS_CHANNEL = "eventsync_live_bus";

  // -------------------------------------------------------------------------
  // 1. Light / Dark Theme Toggle
  // -------------------------------------------------------------------------
  function applyTheme(mode) {
    const resolved = mode === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", resolved);
    const btn = document.getElementById("theme-toggle-btn");
    if (btn) {
      btn.textContent = resolved === "dark" ? "Light Mode" : "Dark Mode";
    }
  }

  function initThemeToggle() {
    let saved = "light";
    try {
      saved = localStorage.getItem(THEME_KEY) || "light";
    } catch (_e) {}
    applyTheme(saved);

    const btn = document.getElementById("theme-toggle-btn");
    if (btn) {
      btn.addEventListener("click", () => {
        const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
        try { localStorage.setItem(THEME_KEY, next); } catch (_e) {}
        applyTheme(next);
      });
    }
  }

  // -------------------------------------------------------------------------
  // 2. Sidebar Hide/Enable, Mobile Drawer, Password Toggle, Panels & Copy
  // -------------------------------------------------------------------------
  function applySidebarCollapsed(collapsed) {
    const shell = document.getElementById("app-shell");
    const toggleBtn = document.getElementById("sidebar-toggle-btn");
    const labelSpan = document.getElementById("sidebar-toggle-label");
    document.documentElement.classList.toggle("sidebar-collapsed", collapsed);
    if (shell) {
      shell.classList.toggle("is-collapsed", collapsed);
    }
    if (toggleBtn) {
      toggleBtn.setAttribute("aria-expanded", collapsed ? "false" : "true");
      toggleBtn.title = collapsed ? "Show Sidebar" : "Hide Sidebar";
    }
    if (labelSpan) {
      labelSpan.textContent = collapsed ? "Show Menu" : "Hide Menu";
    }
  }

  function initNavigationHelpers() {
    const sidebar = document.getElementById("app-sidebar");
    const menuBtn = document.getElementById("mobile-menu-btn");
    const desktopToggle = document.getElementById("sidebar-toggle-btn");

    let initialCollapsed = false;
    try {
      initialCollapsed = localStorage.getItem(SIDEBAR_KEY) === "1";
    } catch (_e) {}
    applySidebarCollapsed(initialCollapsed);

    if (desktopToggle) {
      desktopToggle.addEventListener("click", () => {
        const shell = document.getElementById("app-shell");
        const next = !(shell && shell.classList.contains("is-collapsed"));
        try { localStorage.setItem(SIDEBAR_KEY, next ? "1" : "0"); } catch (_e) {}
        applySidebarCollapsed(next);
      });
    }

    if (sidebar && menuBtn) {
      menuBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        sidebar.classList.toggle("open");
      });
      document.addEventListener("click", (e) => {
        if (sidebar.classList.contains("open") && !sidebar.contains(e.target) && e.target !== menuBtn) {
          sidebar.classList.remove("open");
        }
      });
    }

    document.addEventListener("click", (e) => {
      const pwBtn = e.target.closest("[data-toggle-password]");
      if (pwBtn) {
        const inp = document.getElementById(pwBtn.getAttribute("data-toggle-password"));
        if (inp) {
          const show = inp.type === "password";
          inp.type = show ? "text" : "password";
          pwBtn.textContent = show ? "Hide" : "Show";
        }
        return;
      }

      const trigger = e.target.closest("[data-toggle-target]");
      if (!trigger) return;
      const targetId = trigger.getAttribute("data-toggle-target");
      const target = document.getElementById(targetId);
      if (!target) return;
      const group = trigger.getAttribute("data-toggle-group");
      if (group) {
        document.querySelectorAll(`[data-panel-group="${group}"]`).forEach((el) => {
          if (el.id !== targetId) el.classList.add("hidden");
        });
      }
      target.classList.toggle("hidden");
    });

    document.querySelectorAll(".alert[data-auto-dismiss]").forEach((el) => {
      setTimeout(() => el.remove(), 4500);
    });
    document.querySelectorAll(".alert-dismiss").forEach((btn) => {
      btn.addEventListener("click", () => btn.closest(".alert")?.remove());
    });

    document.addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-copy-text]");
      if (!btn) return;
      const text = btn.getAttribute("data-copy-text");
      if (!text) return;
      try {
        await navigator.clipboard.writeText(text);
        const orig = btn.textContent;
        btn.textContent = "Copied";
        setTimeout(() => { btn.textContent = orig; }, 1200);
      } catch (_err) {}
    });
  }

  function escapeHtml(str) {
    const div = document.createElement("div");
    div.textContent = str == null ? "" : String(str);
    return div.innerHTML;
  }

  function formatLocalTime(isoString) {
    if (!isoString) return "—";
    const d = new Date(isoString);
    if (Number.isNaN(d.getTime())) return isoString;
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }

  function generateUuid() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return window.crypto.randomUUID();
    }
    return "idem-" + Date.now() + "-" + Math.random().toString(16).slice(2, 10);
  }

  function showLiveToast(message) {
    const stack = document.getElementById("toast-stack");
    if (!stack || !message) return;
    const item = document.createElement("div");
    item.className = "toast-item";
    item.textContent = message;
    stack.appendChild(item);
    setTimeout(() => item.remove(), 3800);
  }

  function playBeep(isSuccess) {
    const toggle = document.getElementById("kiosk-beep-toggle");
    if (!toggle || !toggle.checked) return;
    try {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      const ctx = new Ctx();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.value = isSuccess ? 784 : 260;
      gain.gain.value = 0.08;
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + (isSuccess ? 0.14 : 0.22));
    } catch (_e) {}
  }

  // -------------------------------------------------------------------------
  // 3. Live Token Expiry Countdowns
  // -------------------------------------------------------------------------
  function updateCountdowns() {
    const nowMs = Date.now();
    document.querySelectorAll("[data-expires-at]").forEach((el) => {
      const status = el.getAttribute("data-token-status");
      if (status === "checked_in" || status === "revoked") return;

      const expMs = Date.parse(el.getAttribute("data-expires-at"));
      if (Number.isNaN(expMs)) return;

      const diffSec = Math.floor((expMs - nowMs) / 1000);
      el.classList.remove("is-ok", "is-warn", "is-expired");

      if (diffSec <= 0) {
        const ago = Math.max(1, Math.abs(diffSec));
        el.textContent = `Expired ${ago}s ago`;
        el.classList.add("is-expired");
        const rowBadge = el.closest("[data-code-container]")?.querySelector("[data-code-status-badge]");
        if (rowBadge && rowBadge.textContent.trim().toLowerCase() === "active") {
          rowBadge.textContent = "expired";
          rowBadge.className = "badge badge-expired";
        }
      } else {
        const mins = Math.floor(diffSec / 60);
        const secs = diffSec % 60;
        el.textContent = mins > 0 ? `${mins}m ${String(secs).padStart(2, "0")}s left` : `${secs}s left`;
        el.classList.add(diffSec <= 45 ? "is-warn" : "is-ok");
      }
    });
  }

  // -------------------------------------------------------------------------
  // 4. Resilient Live SSE Synchronization (Single-Leader + Health Recovery)
  // -------------------------------------------------------------------------
  let lastSyncMs = Date.now();
  let sseSource = null;
  let lastVersionSeen = 0;
  let liveBus = null;
  let healthProbeInFlight = false;
  const TAB_ID = generateUuid();
  const LEADER_KEY = "eventsync_sse_leader";

  try {
    if (window.BroadcastChannel) {
      liveBus = new BroadcastChannel(LIVE_BUS_CHANNEL);
    }
  } catch (_e) {}

  function readLeader() {
    try {
      const raw = localStorage.getItem(LEADER_KEY);
      return raw ? JSON.parse(raw) : null;
    } catch (_e) {
      return null;
    }
  }

  function isLeaderAlive() {
    const info = readLeader();
    return Boolean(info && info.id && Date.now() - Number(info.ts || 0) < 5000);
  }

  function claimLeadership() {
    try {
      localStorage.setItem(LEADER_KEY, JSON.stringify({ id: TAB_ID, ts: Date.now() }));
    } catch (_e) {}
  }

  function closeLiveStream() {
    if (sseSource) {
      sseSource.close();
      sseSource = null;
    }
  }

  function releaseLeadership() {
    closeLiveStream();
    try {
      const info = readLeader();
      if (info && info.id === TAB_ID) {
        localStorage.removeItem(LEADER_KEY);
      }
    } catch (_e) {}
  }

  function setSyncState(state, detailText) {
    const pill = document.getElementById("live-sync-pill");
    const label = document.getElementById("last-sync-text");
    const banner = document.getElementById("connection-banner");
    const bannerMsg = document.getElementById("connection-banner-msg");

    if (!pill || !label) return;
    pill.classList.remove("is-live", "is-stale", "is-disconnected");

    if (state === "live") {
      pill.classList.add("is-live");
      label.textContent = detailText;
      if (banner) banner.classList.add("hidden");
    } else if (state === "stale") {
      pill.classList.add("is-stale");
      label.textContent = detailText;
      if (banner && bannerMsg) {
        bannerMsg.textContent = "Live stream delayed — verifying connection.";
        banner.classList.remove("hidden");
      }
    } else {
      pill.classList.add("is-disconnected");
      label.textContent = "Disconnected";
      if (banner && bannerMsg) {
        bannerMsg.textContent = "Disconnected from server. Displayed counts are paused until reconnected.";
        banner.classList.remove("hidden");
      }
    }
  }

  async function verifyHealthAndRecover() {
    if (healthProbeInFlight || document.visibilityState === "hidden") return;
    healthProbeInFlight = true;
    try {
      const resp = await fetch("/api/health", { headers: { Accept: "application/json" }, cache: "no-store" });
      if (!resp.ok) throw new Error("Health failed");
      const info = await resp.json();
      lastSyncMs = Date.now();
      if (info.state_version && Number(info.state_version) > lastVersionSeen) {
        lastVersionSeen = Number(info.state_version);
        fetchLiveSnapshot();
      }
      if (!sseSource) {
        claimLeadership();
        startLiveStream(true);
      }
      refreshRelativeSyncLabel();
    } catch (_e) {
      setSyncState("disconnected", "Disconnected");
    } finally {
      healthProbeInFlight = false;
    }
  }

  function refreshRelativeSyncLabel() {
    const pill = document.getElementById("live-sync-pill");
    if (!pill) return;

    const elapsedSec = Math.max(0, Math.floor((Date.now() - lastSyncMs) / 1000));
    const timeStr = new Date(lastSyncMs).toLocaleTimeString([], {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });

    if (pill.classList.contains("is-disconnected")) {
      return;
    }

    if (elapsedSec > 10) {
      // Confirm with lightweight /api/health before ever showing a stale warning.
      verifyHealthAndRecover();
      if (elapsedSec > 18) {
        setSyncState("stale", `Reconnecting (${elapsedSec}s)`);
      }
    } else {
      setSyncState("live", `Live · ${timeStr}`);
    }
  }

  function applyLiveSnapshot(data) {
    if (!data || !data.ok) return;
    lastSyncMs = Date.now();
    if (data.meta && data.meta.state_version) {
      lastVersionSeen = Math.max(lastVersionSeen, Number(data.meta.state_version));
    }

    if (data.kpis) {
      const mapping = {
        open_sessions: data.kpis.open_sessions,
        total_checked_in: data.kpis.total_checked_in,
        available_seats: data.kpis.available_seats,
        active_tokens: data.kpis.active_tokens,
      };
      Object.entries(mapping).forEach(([key, val]) => {
        const el = document.querySelector(`[data-live-kpi="${key}"]`);
        if (el && String(el.textContent).trim() !== String(val)) {
          el.textContent = String(val);
          el.closest(".kpi-card")?.classList.add("live-flash");
          setTimeout(() => el.closest(".kpi-card")?.classList.remove("live-flash"), 900);
        }
      });
    }

    if (Array.isArray(data.sessions)) {
      data.sessions.forEach((s) => {
        document.querySelectorAll(`[data-session-id="${s.id}"]`).forEach((card) => {
          const countEl = card.querySelector("[data-session-checked-in]");
          const seatsEl = card.querySelector("[data-session-max-seats]");
          const remEl = card.querySelector("[data-session-remaining]");
          const tokEl = card.querySelector("[data-session-active-tokens]");
          const fillEl = card.querySelector("[data-session-progress]");
          const statusEl = card.querySelector("[data-session-status]");

          let changed = false;
          if (countEl && countEl.textContent !== String(s.checked_in_count)) {
            countEl.textContent = String(s.checked_in_count);
            changed = true;
          }
          if (seatsEl) seatsEl.textContent = String(s.max_seats);
          if (remEl) remEl.textContent = String(s.remaining_seats);
          if (tokEl) tokEl.textContent = String(s.active_tokens_count);
          if (statusEl) {
            statusEl.textContent = s.status;
            statusEl.className = `badge badge-${s.status}`;
          }
          if (fillEl) {
            const pct = s.occupancy_pct || 0;
            fillEl.style.width = `${Math.min(100, pct)}%`;
            fillEl.classList.toggle("is-full", s.remaining_seats <= 0);
            fillEl.classList.toggle("is-high", s.remaining_seats > 0 && pct >= 80);
          }
          if (changed) {
            card.classList.add("live-flash");
            setTimeout(() => card.classList.remove("live-flash"), 900);
          }
        });
      });
    }

    const checkinsBody = document.getElementById("live-recent-checkins-body");
    if (checkinsBody && Array.isArray(data.recent_checkins)) {
      if (data.recent_checkins.length === 0) {
        checkinsBody.innerHTML = '<tr><td colspan="5" class="muted" style="text-align:center;">No check-ins recorded yet.</td></tr>';
      } else {
        checkinsBody.innerHTML = data.recent_checkins
          .slice(0, 10)
          .map(
            (c) => `
            <tr>
              <td class="mono">${escapeHtml(c.id)}</td>
              <td><strong>${escapeHtml(c.participant_label)}</strong> <span class="muted mono text-sm">(${escapeHtml(c.participant_ref)})</span></td>
              <td class="mono">${escapeHtml(c.session_id)}</td>
              <td><span class="badge badge-neutral">${escapeHtml(c.kiosk_label)}</span></td>
              <td class="mono text-sm">${escapeHtml(formatLocalTime(c.checked_in_at))}</td>
            </tr>`
          )
          .join("");
      }
    }

    if (Array.isArray(data.my_passes)) {
      data.my_passes.forEach((p) => {
        const card = document.querySelector(`[data-pass-id="${p.id}"]`);
        if (!card) return;
        const badge = card.querySelector("[data-code-status-badge]");
        const countdown = card.querySelector("[data-expires-at]");
        const tokenEl = card.querySelector("[data-pass-token]");
        if (badge && badge.textContent.trim().toLowerCase() !== p.effective_status.replace("_", " ")) {
          badge.textContent = p.effective_status.replace("_", " ");
          badge.className = `badge badge-${p.effective_status}`;
          card.classList.add("live-flash");
          setTimeout(() => card.classList.remove("live-flash"), 900);
        }
        if (tokenEl && tokenEl.textContent.trim() !== p.token_code) {
          tokenEl.textContent = p.token_code;
        }
        if (countdown) {
          countdown.setAttribute("data-expires-at", p.expires_at);
          countdown.setAttribute("data-token-status", p.effective_status);
          if (p.effective_status === "checked_in") {
            countdown.textContent = `Checked in at ${formatLocalTime(p.checked_in_at)}`;
            countdown.className = "countdown-text is-ok";
          } else if (p.effective_status === "revoked") {
            countdown.textContent = "Revoked by organizer";
            countdown.className = "countdown-text is-expired";
          }
        }
      });
    }

    refreshRelativeSyncLabel();
  }

  async function fetchLiveSnapshot() {
    const syncContainer = document.querySelector("[data-live-root]");
    if (!syncContainer) return;

    const params = new URLSearchParams(window.location.search);
    const selectedSession = syncContainer.getAttribute("data-active-session");
    if (selectedSession && !params.has("session_id")) {
      params.set("session_id", selectedSession);
    }
    const qs = params.toString();
    const url = "/api/live/snapshot" + (qs ? `?${qs}` : "");

    try {
      const resp = await fetch(url, { headers: { Accept: "application/json" } });
      if (!resp.ok) throw new Error("Snapshot fetch failed");
      const data = await resp.json();
      applyLiveSnapshot(data);
    } catch (_err) {
      setSyncState("disconnected", "Disconnected");
    }
  }

  function startLiveStream(force) {
    const pill = document.getElementById("live-sync-pill");
    if (!pill) return;

    const cur = readLeader();
    if (!force && cur && cur.id !== TAB_ID && Date.now() - Number(cur.ts || 0) < 5000) {
      closeLiveStream();
      refreshRelativeSyncLabel();
      return;
    }
    claimLeadership();

    if (sseSource && !force) return;
    closeLiveStream();
    sseSource = new EventSource("/api/stream");

    sseSource.addEventListener("connected", () => {
      lastSyncMs = Date.now();
      claimLeadership();
      if (liveBus) liveBus.postMessage({ type: "heartbeat", ts: lastSyncMs });
      refreshRelativeSyncLabel();
    });

    sseSource.addEventListener("heartbeat", (evt) => {
      lastSyncMs = Date.now();
      claimLeadership();
      if (liveBus) liveBus.postMessage({ type: "heartbeat", ts: lastSyncMs });
      try {
        const data = JSON.parse(evt.data);
        if (data.version && Number(data.version) > lastVersionSeen) {
          lastVersionSeen = Number(data.version);
          fetchLiveSnapshot();
        }
      } catch (_e) {}
      refreshRelativeSyncLabel();
    });

    sseSource.addEventListener("state_update", (evt) => {
      lastSyncMs = Date.now();
      claimLeadership();
      try {
        const data = JSON.parse(evt.data);
        if (data.version) lastVersionSeen = Math.max(lastVersionSeen, Number(data.version));
        if (data.action === "CHECKIN_ACCEPTED") {
          showLiveToast(`Check-in recorded for ${data.session_id || "session"}`);
        }
        if (liveBus) liveBus.postMessage({ type: "sync", version: data.version, action: data.action, session_id: data.session_id });
      } catch (_e) {}
      fetchLiveSnapshot();
    });

    sseSource.onerror = () => {
      closeLiveStream();
      verifyHealthAndRecover();
    };
  }

  function initLiveLifecycle() {
    const pill = document.getElementById("live-sync-pill");
    if (!pill) return;

    startLiveStream(true);
    setInterval(() => {
      if (document.visibilityState === "hidden") return;
      const cur = readLeader();
      if (cur && cur.id === TAB_ID && sseSource) {
        claimLeadership();
      } else if (!isLeaderAlive()) {
        startLiveStream(true);
      }
    }, 2000);

    if (liveBus) {
      liveBus.onmessage = (evt) => {
        if (!evt.data) return;
        if (evt.data.type === "heartbeat") {
          lastSyncMs = Date.now();
          refreshRelativeSyncLabel();
        } else if (evt.data.type === "sync" && Number(evt.data.version || 0) > lastVersionSeen) {
          lastSyncMs = Date.now();
          if (evt.data.action === "CHECKIN_ACCEPTED") {
            showLiveToast(`Check-in recorded for ${evt.data.session_id || "session"}`);
          }
          fetchLiveSnapshot();
        }
      };
    }

    window.addEventListener("pagehide", releaseLeadership);
    window.addEventListener("beforeunload", releaseLeadership);
    document.addEventListener("submit", (e) => {
      if (e.target && e.target.id !== "kiosk-checkin-form") {
        releaseLeadership();
      }
    });
    document.addEventListener("click", (e) => {
      const link = e.target.closest("a[href]");
      if (link && !link.target && link.origin === window.location.origin && !link.hasAttribute("download")) {
        releaseLeadership();
      }
    });
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "hidden") {
        releaseLeadership();
      } else {
        lastSyncMs = Date.now();
        startLiveStream(true);
        fetchLiveSnapshot();
      }
    });

    const reconnectBtn = document.getElementById("reconnect-btn");
    if (reconnectBtn) {
      reconnectBtn.addEventListener("click", () => {
        releaseLeadership();
        verifyHealthAndRecover();
      });
    }

    window.addEventListener("online", () => {
      lastSyncMs = Date.now();
      startLiveStream(true);
      fetchLiveSnapshot();
    });
    window.addEventListener("offline", () => {
      setSyncState("disconnected", "Disconnected");
    });

    setInterval(refreshRelativeSyncLabel, 1000);
  }

  // -------------------------------------------------------------------------
  // 5. Kiosk Check-In & Quick Fill
  // -------------------------------------------------------------------------
  function initKioskForm() {
    const form = document.getElementById("kiosk-checkin-form");
    if (!form) return;

    const tokenInput = document.getElementById("kiosk-token-input");
    const sessionSelect = document.getElementById("kiosk-session-select");
    const kioskInput = document.getElementById("kiosk-label-input");
    const idemInput = document.getElementById("kiosk-idem-input");
    const submitBtn = document.getElementById("kiosk-submit-btn");
    const outcomeBox = document.getElementById("kiosk-outcome-box");
    const beepToggle = document.getElementById("kiosk-beep-toggle");
    const csrfMeta = document.querySelector('meta[name="csrf-token"]');

    if (kioskInput) {
      try {
        const savedLabel = sessionStorage.getItem(KIOSK_LABEL_KEY);
        if (savedLabel) kioskInput.value = savedLabel;
        kioskInput.addEventListener("change", () => {
          sessionStorage.setItem(KIOSK_LABEL_KEY, kioskInput.value.trim() || "Kiosk-1");
        });
      } catch (_e) {}
    }

    if (beepToggle) {
      try {
        beepToggle.checked = localStorage.getItem(KIOSK_BEEP_KEY) !== "0";
        beepToggle.addEventListener("change", () => {
          localStorage.setItem(KIOSK_BEEP_KEY, beepToggle.checked ? "1" : "0");
        });
      } catch (_e) {}
    }

    function rotateIdempotencyKey() {
      if (idemInput) idemInput.value = generateUuid();
    }

    if (tokenInput) {
      tokenInput.addEventListener("input", () => {
        tokenInput.value = tokenInput.value.toUpperCase();
        rotateIdempotencyKey();
      });
    }
    if (sessionSelect) {
      sessionSelect.addEventListener("change", rotateIdempotencyKey);
    }

    document.addEventListener("click", (e) => {
      const fillBtn = e.target.closest("[data-fill-token]");
      if (!fillBtn || !tokenInput) return;
      tokenInput.value = fillBtn.getAttribute("data-fill-token") || "";
      rotateIdempotencyKey();
      tokenInput.focus();
    });

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!tokenInput || !sessionSelect || !submitBtn) return;

      const payload = {
        session_id: sessionSelect.value,
        token_code: tokenInput.value.trim().toUpperCase(),
        kiosk_label: kioskInput ? kioskInput.value.trim() || "Kiosk-1" : "Kiosk-1",
        idempotency_key: idemInput ? idemInput.value : generateUuid(),
      };

      submitBtn.disabled = true;
      const origBtnText = submitBtn.textContent;
      submitBtn.textContent = "Verifying...";

      try {
        const resp = await fetch("/api/checkin", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Accept: "application/json",
            "X-CSRF-Token": csrfMeta ? csrfMeta.getAttribute("content") : "",
            "X-Idempotency-Key": payload.idempotency_key,
          },
          body: JSON.stringify(payload),
        });
        const data = await resp.json();

        if (outcomeBox) {
          outcomeBox.classList.remove("hidden", "outcome-success", "outcome-conflict", "outcome-error");
          if (resp.ok && data.ok) {
            playBeep(true);
            outcomeBox.classList.add("outcome-success");
            outcomeBox.innerHTML = `
              <div class="flex-between">
                <strong>Check-In Confirmed${data.idempotent_replay ? " (Replay)" : ""}</strong>
                <span class="badge badge-accepted mono">${escapeHtml(data.checkin_id || "")}</span>
              </div>
              <div style="margin-top:0.35rem;">${escapeHtml(data.message)}</div>
            `;
            tokenInput.value = "";
            rotateIdempotencyKey();
          } else if (resp.status === 409) {
            playBeep(false);
            outcomeBox.classList.add("outcome-conflict");
            outcomeBox.innerHTML = `
              <div class="flex-between">
                <strong>${escapeHtml(data.code || "CONFLICT")}</strong>
                <span class="badge badge-conflict">Not Counted</span>
              </div>
              <div style="margin-top:0.35rem;">${escapeHtml(data.message)}</div>
            `;
          } else {
            playBeep(false);
            outcomeBox.classList.add("outcome-error");
            outcomeBox.innerHTML = `
              <div class="flex-between">
                <strong>${escapeHtml(data.code || "REJECTED")}</strong>
                <span class="badge badge-rejected">Rejected</span>
              </div>
              <div style="margin-top:0.35rem;">${escapeHtml(data.message)}</div>
            `;
          }
        }
        fetchLiveSnapshot();
      } catch (_err) {
        if (outcomeBox) {
          outcomeBox.classList.remove("hidden", "outcome-success", "outcome-conflict");
          outcomeBox.classList.add("outcome-error");
          outcomeBox.innerHTML = `
            <strong>Network Error — Retry Safe</strong>
            <div style="margin-top:0.3rem;">Server unreachable. Your idempotency key is preserved; you can safely submit again.</div>
          `;
        }
      } finally {
        submitBtn.disabled = false;
        submitBtn.textContent = origBtnText;
        tokenInput.focus();
      }
    });
  }

  function initAuthTabs() {
    const tabBtns = document.querySelectorAll("[data-auth-tab]");
    const panels = document.querySelectorAll("[data-auth-panel]");
    if (!tabBtns.length) return;

    function activateTab(target) {
      tabBtns.forEach((b) => b.classList.toggle("active", b.getAttribute("data-auth-tab") === target));
      panels.forEach((p) => p.classList.toggle("hidden", p.getAttribute("data-auth-panel") !== target));
    }

    tabBtns.forEach((btn) => {
      btn.addEventListener("click", () => {
        activateTab(btn.getAttribute("data-auth-tab"));
      });
    });

    document.addEventListener("click", (e) => {
      const fillBtn = e.target.closest("[data-autofill-user]");
      if (!fillBtn) return;
      const userInp = document.getElementById("login-username");
      const passInp = document.getElementById("login-password");
      if (!userInp || !passInp) return;

      activateTab("signin");
      userInp.value = fillBtn.getAttribute("data-autofill-user") || "";
      passInp.value = fillBtn.getAttribute("data-autofill-pass") || "";
      const origText = fillBtn.textContent;
      fillBtn.textContent = "Filled";
      setTimeout(() => { fillBtn.textContent = origText; }, 1200);
      const submitBtn = userInp.closest("form")?.querySelector('button[type="submit"]');
      if (submitBtn) submitBtn.focus();
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    initThemeToggle();
    initNavigationHelpers();
    initAuthTabs();
    initKioskForm();
    updateCountdowns();
    setInterval(updateCountdowns, 1000);
    initLiveLifecycle();
  });
})();
