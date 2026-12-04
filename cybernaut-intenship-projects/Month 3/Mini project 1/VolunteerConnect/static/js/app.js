/* VolunteerConnect - Live Shift Planner | Light/Dark Theme Studio, Demo Auto-Login, Global Notices & Sync */
(function () {
  "use strict";

  const THEME_KEY = "vc_theme_mode";
  const ACCENT_KEY = "vc_theme_accent";
  const DENSITY_KEY = "vc_ui_density";
  const POLL_INTERVAL_MS = 2000;

  let failureCount = 0;
  let syncPaused = false;
  let lastRevision = null;
  let lastSuccessTime = null;
  let bc = null;

  try {
    if ("BroadcastChannel" in window) {
      bc = new BroadcastChannel("volunteerconnect_live_sync");
      bc.onmessage = function () {
        if (!syncPaused) fetchLiveState(true);
      };
    }
  } catch (_) {
    bc = null;
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function uuidKey() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return window.crypto.randomUUID();
    }
    return "vc-" + Date.now() + "-" + Math.random().toString(16).slice(2);
  }

  function getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute("content") : "";
  }

  function applyCsrfToken(token) {
    if (!token) return;
    const meta = document.querySelector('meta[name="csrf-token"]');
    if (meta) meta.setAttribute("content", token);
    document.querySelectorAll('input[name="csrfmiddlewaretoken"]').forEach(function (input) {
      input.value = token;
    });
  }

  let csrfRefreshPromise = null;
  async function refreshCsrfTokens() {
    if (csrfRefreshPromise) return csrfRefreshPromise;
    csrfRefreshPromise = (async function () {
      try {
        const resp = await fetch("/api/csrf-token/", {
          method: "GET",
          credentials: "same-origin",
          headers: { Accept: "application/json" },
          cache: "no-store",
        });
        if (!resp.ok) return "";
        const data = await resp.json();
        if (data && data.csrfToken) {
          applyCsrfToken(data.csrfToken);
          return data.csrfToken;
        }
      } catch (_) {
      } finally {
        csrfRefreshPromise = null;
      }
      return "";
    })();
    return csrfRefreshPromise;
  }

  let authBc = null;
  try {
    if ("BroadcastChannel" in window) {
      authBc = new BroadcastChannel("volunteerconnect_auth_sync");
      authBc.onmessage = function () {
        refreshCsrfTokens();
      };
    }
  } catch (_) {
    authBc = null;
  }

  function notifyAuthChanged() {
    if (authBc) {
      try {
        authBc.postMessage({ ts: Date.now() });
      } catch (_) {}
    }
    try {
      localStorage.setItem("vc_auth_sync_ts", String(Date.now()));
    } catch (_) {}
  }

  function initCsrfResilience() {
    window.addEventListener("pageshow", function (event) {
      if (event.persisted) {
        if (document.getElementById("login-form") || document.getElementById("register-form")) {
          window.location.reload();
        } else {
          refreshCsrfTokens();
        }
      }
    });

    document.addEventListener("visibilitychange", function () {
      if (!document.hidden) {
        refreshCsrfTokens();
      }
    });

    window.addEventListener("storage", function (event) {
      if (event.key === "vc_auth_sync_ts") {
        refreshCsrfTokens();
      }
    });

    document.querySelectorAll('form[method="post"], form[method="POST"]').forEach(function (form) {
      const action = form.getAttribute("action") || "";
      const isAuthOrLogout =
        form.id === "login-form" ||
        form.id === "register-form" ||
        action.indexOf("/logout") !== -1;
      if (!isAuthOrLogout) return;

      form.addEventListener("submit", async function (event) {
        if (form.dataset.csrfSynced === "1") {
          delete form.dataset.csrfSynced;
          return;
        }
        event.preventDefault();
        await refreshCsrfTokens();
        notifyAuthChanged();
        form.dataset.csrfSynced = "1";
        HTMLFormElement.prototype.submit.call(form);
      });
    });
  }

  /* ---------------- Light / Dark Theme & Color Palette ---------------- */
  function normalizeTheme(mode) {
    return mode === "dark" ? "dark" : "light";
  }

  function applyTheme(mode, accent, density) {
    const resolved = normalizeTheme(mode);
    document.documentElement.setAttribute("data-theme", resolved);
    document.documentElement.setAttribute("data-accent", accent);
    document.documentElement.setAttribute("data-density", density);

    document.querySelectorAll("[data-set-theme]").forEach(function (btn) {
      btn.classList.toggle("active", btn.getAttribute("data-set-theme") === resolved);
    });
    document.querySelectorAll("[data-set-accent]").forEach(function (btn) {
      btn.classList.toggle("active", btn.getAttribute("data-set-accent") === accent);
    });
    document.querySelectorAll("[data-set-density]").forEach(function (btn) {
      btn.classList.toggle("active", btn.getAttribute("data-set-density") === density);
    });
  }

  function initTheme() {
    const savedMode = normalizeTheme(localStorage.getItem(THEME_KEY) || "light");
    const savedAccent = localStorage.getItem(ACCENT_KEY) || "teal";
    const savedDensity = localStorage.getItem(DENSITY_KEY) || "comfortable";
    applyTheme(savedMode, savedAccent, savedDensity);

    document.querySelectorAll("[data-set-theme]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const mode = normalizeTheme(btn.getAttribute("data-set-theme"));
        localStorage.setItem(THEME_KEY, mode);
        applyTheme(
          mode,
          localStorage.getItem(ACCENT_KEY) || "teal",
          localStorage.getItem(DENSITY_KEY) || "comfortable"
        );
      });
    });

    document.querySelectorAll("[data-set-accent]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const accent = btn.getAttribute("data-set-accent") || "teal";
        localStorage.setItem(ACCENT_KEY, accent);
        applyTheme(
          localStorage.getItem(THEME_KEY) || "light",
          accent,
          localStorage.getItem(DENSITY_KEY) || "comfortable"
        );
      });
    });

    document.querySelectorAll("[data-set-density]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const density = btn.getAttribute("data-set-density") || "comfortable";
        localStorage.setItem(DENSITY_KEY, density);
        applyTheme(
          localStorage.getItem(THEME_KEY) || "light",
          localStorage.getItem(ACCENT_KEY) || "teal",
          density
        );
      });
    });

    function bindPopover(triggerId, popoverId, otherPopoverId) {
      const trigger = document.getElementById(triggerId);
      const pop = document.getElementById(popoverId);
      if (!trigger || !pop) return;
      trigger.addEventListener("click", function (e) {
        e.stopPropagation();
        if (otherPopoverId) {
          const other = document.getElementById(otherPopoverId);
          if (other) other.hidden = true;
        }
        pop.hidden = !pop.hidden;
      });
      document.addEventListener("click", function (e) {
        if (!pop.hidden && !pop.contains(e.target) && e.target !== trigger && !trigger.contains(e.target)) {
          pop.hidden = true;
        }
      });
    }

    bindPopover("theme-popover-trigger", "theme-popover", "notices-popover");
    bindPopover("notices-popover-trigger", "notices-popover", "theme-popover");
  }

  /* ---------------- Role Portal Selector & Demo Auto-Fill Login ---------------- */
  function initPortalChoiceAndDemoLogin() {
    const hiddenInput = document.getElementById("id_portal_choice");
    const buttons = document.querySelectorAll("[data-portal-choice]");
    const badge = document.getElementById("selected-portal-badge");

    if (hiddenInput && buttons.length) {
      buttons.forEach(function (btn) {
        btn.addEventListener("click", function () {
          const val = btn.getAttribute("data-portal-choice");
          hiddenInput.value = val;
          buttons.forEach(function (b) {
            b.classList.toggle("active", b === btn);
          });
          if (badge) {
            badge.textContent = btn.getAttribute("data-portal-badge") || "Portal Sign In";
          }
        });
      });
    }

    const demoBtns = document.querySelectorAll(".js-demo-login");
    if (demoBtns.length) {
      demoBtns.forEach(function (btn) {
        btn.addEventListener("click", async function () {
          const u = btn.getAttribute("data-username") || "";
          const p = btn.getAttribute("data-password") || "";
          const role = btn.getAttribute("data-role") || "auto";

          const userInput = document.getElementById("id_username");
          const pwdInput = document.getElementById("id_password");
          const loginForm = document.getElementById("login-form");

          if (userInput) userInput.value = u;
          if (pwdInput) pwdInput.value = p;
          if (hiddenInput) hiddenInput.value = role;

          buttons.forEach(function (b) {
            b.classList.toggle("active", b.getAttribute("data-portal-choice") === role);
          });
          if (badge) {
            badge.textContent = btn.getAttribute("data-role-label") || "Signing In";
          }

          if (loginForm) {
            btn.disabled = true;
            await refreshCsrfTokens();
            notifyAuthChanged();
            loginForm.dataset.csrfSynced = "1";
            HTMLFormElement.prototype.submit.call(loginForm);
          }
        });
      });
    }
  }

  /* ---------------- Workspace Tabs ---------------- */
  function initTabs() {
    const containers = document.querySelectorAll("[data-tabs-root]");
    if (!containers.length) return;

    const storageKey = "vc_active_tab:" + window.location.pathname;
    containers.forEach(function (root) {
      const buttons = Array.from(root.querySelectorAll(".js-tab-btn"));
      const panels = Array.from(root.querySelectorAll(".tab-panel"));
      if (!buttons.length || !panels.length) return;

      function activate(tabId) {
        buttons.forEach(function (b) {
          b.classList.toggle("active", b.getAttribute("data-tab") === tabId);
        });
        panels.forEach(function (p) {
          p.hidden = p.getAttribute("data-tab-panel") !== tabId;
        });
        try {
          sessionStorage.setItem(storageKey, tabId);
        } catch (_) {}
      }

      const saved = (function () {
        try {
          return sessionStorage.getItem(storageKey);
        } catch (_) {
          return null;
        }
      })();
      const validSaved = buttons.some(function (b) { return b.getAttribute("data-tab") === saved; });
      activate(validSaved ? saved : buttons[0].getAttribute("data-tab"));

      buttons.forEach(function (btn) {
        btn.addEventListener("click", function () {
          activate(btn.getAttribute("data-tab"));
        });
      });
    });
  }

  /* ---------------- Modals (<dialog>) ---------------- */
  function initModals() {
    document.addEventListener("click", function (event) {
      const openBtn = event.target.closest("[data-open-modal]");
      if (openBtn) {
        const id = openBtn.getAttribute("data-open-modal");
        const dlg = document.getElementById(id);
        if (dlg && typeof dlg.showModal === "function") {
          dlg.showModal();
        }
        return;
      }

      const closeBtn = event.target.closest("[data-close-modal]");
      if (closeBtn) {
        const dlg = closeBtn.closest("dialog");
        if (dlg) dlg.close();
        return;
      }

      if (event.target.tagName === "DIALOG" && event.target.classList.contains("vc-modal")) {
        const rect = event.target.getBoundingClientRect();
        const outside =
          event.clientX < rect.left ||
          event.clientX > rect.right ||
          event.clientY < rect.top ||
          event.clientY > rect.bottom;
        if (outside) event.target.close();
      }
    });
  }

  /* ---------------- Toast Feedback ---------------- */
  function showToast(message, variant) {
    const stack = document.getElementById("toast-stack");
    if (!stack || !message) return;

    const toast = document.createElement("div");
    toast.className = "toast toast-" + (variant || "info");
    toast.setAttribute("role", "status");
    toast.innerHTML =
      "<div>" + escapeHtml(message) + "</div>" +
      '<button type="button" class="toast-close" aria-label="Dismiss">&times;</button>';

    toast.querySelector(".toast-close").addEventListener("click", function () {
      toast.remove();
    });
    stack.appendChild(toast);
    setTimeout(function () {
      if (toast.isConnected) toast.remove();
    }, 5200);
  }

  /* ---------------- Idempotent Mutation Helper ---------------- */
  async function vcPost(url, payload, triggerBtn) {
    const idempKey = uuidKey();
    if (triggerBtn) triggerBtn.disabled = true;

    try {
      const response = await fetch(url, {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": getCsrfToken(),
          "X-Idempotency-Key": idempKey,
        },
        body: JSON.stringify(payload || {}),
      });

      let data = {};
      try {
        data = await response.json();
      } catch (_) {
        data = { ok: false, message: "Server returned an unexpected response." };
      }

      if (!response.ok || !data.ok) {
        if (response.status === 403 && data && data.error === "CSRF_FAILED") {
          await refreshCsrfTokens();
        }
        showToast(data.message || "Action rejected (" + response.status + ").", "error");
        fetchLiveState(true);
        return { ok: false, status: response.status, data: data };
      }

      if (bc) {
        try {
          bc.postMessage({ revision: data.revision || Date.now() });
        } catch (_) {}
      }
      return { ok: true, status: response.status, data: data };
    } catch (_) {
      setSyncStale("Network error while sending update.");
      showToast("Connection failed. No changes were committed.", "error");
      return { ok: false, status: 0, data: {} };
    } finally {
      if (triggerBtn) triggerBtn.disabled = false;
    }
  }

  /* ---------------- Live Sync Engine & Global Announcements ---------------- */
  function updateSyncIndicator(status, timeDisplay, revision, staleReason) {
    const pill = document.getElementById("sync-pill");
    const label = document.getElementById("sync-label");
    const timeEl = document.getElementById("sync-time");
    const revEl = document.getElementById("sync-rev");
    const banner = document.getElementById("stale-banner");
    const bannerMsg = document.getElementById("stale-banner-msg");
    const toggleBtn = document.getElementById("sync-toggle-btn");

    if (pill) pill.setAttribute("data-status", status);
    if (label) {
      if (status === "live") label.textContent = "Live";
      else if (status === "reconnecting") label.textContent = "Reconnecting";
      else label.textContent = "Disconnected";
    }
    if (timeDisplay && timeEl) timeEl.textContent = timeDisplay;
    if (revision && revEl) revEl.textContent = "Rev #" + revision;
    if (toggleBtn) toggleBtn.textContent = syncPaused ? "Resume" : "Pause";

    if (banner) {
      if (status === "stale") {
        banner.hidden = false;
        if (bannerMsg) {
          const lastText = lastSuccessTime
            ? " Last synced at " + lastSuccessTime + (lastRevision ? " (Rev #" + lastRevision + ")" : "") + "."
            : "";
          bannerMsg.textContent = (staleReason || "Live updates are unavailable.") + lastText + " Displayed values may be stale.";
        }
      } else {
        banner.hidden = true;
      }
    }
  }

  function setSyncStale(reason) {
    updateSyncIndicator("stale", lastSuccessTime || "--:--:--", lastRevision, reason);
  }

  function renderGlobalAnnouncements(announcements) {
    const countEl = document.getElementById("notices-count");
    if (countEl) countEl.textContent = String((announcements || []).length);

    const ticker = document.getElementById("global-broadcast-bar");
    const tickerContent = document.getElementById("global-broadcast-content");
    if (ticker && tickerContent) {
      if (!announcements || !announcements.length) {
        ticker.hidden = true;
      } else {
        const latest = announcements[0];
        const sevClass =
          latest.severity === "urgent"
            ? "badge-danger"
            : latest.severity === "warning"
            ? "badge-warning"
            : "badge-info";
        ticker.hidden = false;
        tickerContent.innerHTML =
          '<span class="badge ' + sevClass + '">' + escapeHtml(latest.severity_label) + "</span>" +
          "<strong>" + escapeHtml(latest.title) + "</strong>" +
          '<span style="color:var(--text-secondary);">— ' + escapeHtml(latest.message) + "</span>";
      }
    }

    const globalPopList = document.getElementById("notices-list-global");
    if (globalPopList) {
      if (!announcements || !announcements.length) {
        globalPopList.innerHTML = '<p class="feed-body" style="margin:0;">No active announcements.</p>';
      } else {
        globalPopList.innerHTML = announcements
          .map(function (a) {
            const sevClass =
              a.severity === "urgent"
                ? "badge-danger"
                : a.severity === "warning"
                ? "badge-warning"
                : "badge-info";
            const deleteBtn = a.can_delete
              ? '<button type="button" class="btn btn-danger btn-xs js-delete-announcement-btn" data-ann-code="' +
                escapeHtml(a.code) +
                '" data-ann-title="' +
                escapeHtml(a.title) +
                '" title="Delete announcement">Delete</button>'
              : "";
            return (
              '<div class="feed-item">' +
              '<div style="display:flex;justify-content:space-between;align-items:center;gap:0.4rem;">' +
              '<span class="badge ' + sevClass + '">' + escapeHtml(a.severity_label) + "</span>" +
              '<div style="display:flex;align-items:center;gap:0.35rem;">' +
              '<span class="feed-time">' + escapeHtml(a.created_display) + "</span>" +
              deleteBtn +
              "</div>" +
              "</div>" +
              '<div class="feed-title">' + escapeHtml(a.title) + "</div>" +
              '<div class="feed-body">' + escapeHtml(a.message) + "</div>" +
              "</div>"
            );
          })
          .join("");
      }
    }
  }

  function renderDashboardPayload(data) {
    const kpiMap = {
      "kpi-published": data.kpis.published_shifts,
      "kpi-open": data.kpis.open_shifts,
      "kpi-vacancies": data.kpis.total_vacancies,
      "kpi-confirmed": data.kpis.confirmed_signups,
      "kpi-pending": data.kpis.pending_approvals,
      "kpi-mine": data.kpis.my_assignments,
    };
    Object.keys(kpiMap).forEach(function (id) {
      const el = document.getElementById(id);
      if (el) el.textContent = String(kpiMap[id]);
    });

    const shiftList = document.getElementById("shift-list");
    if (shiftList) {
      if (!data.shifts.length) {
        shiftList.innerHTML =
          '<div class="empty-state">' +
          "<strong>No shifts match the current filters.</strong>" +
          '<p style="margin:0.4rem 0 0.85rem;font-size:0.85rem;">Try clearing your search or status filter.</p>' +
          '<a class="btn btn-secondary btn-sm" href="' + escapeHtml(window.location.pathname) + '">Reset Filters</a>' +
          "</div>";
      } else {
        shiftList.innerHTML = data.shifts.map(renderShiftCard).join("");
      }
    }

    const annList = document.getElementById("announcements-feed");
    if (annList) {
      if (!data.announcements.length) {
        annList.innerHTML = '<p class="feed-body">No active schedule announcements.</p>';
      } else {
        annList.innerHTML = data.announcements
          .map(function (a) {
            const sevClass =
              a.severity === "urgent"
                ? "badge-danger"
                : a.severity === "warning"
                ? "badge-warning"
                : "badge-info";
            const deleteBtn = a.can_delete
              ? '<button type="button" class="btn btn-danger btn-xs js-delete-announcement-btn" data-ann-code="' +
                escapeHtml(a.code) +
                '" data-ann-title="' +
                escapeHtml(a.title) +
                '">Delete</button>'
              : "";
            return (
              '<div class="feed-item">' +
              '<div style="display:flex;justify-content:space-between;align-items:center;gap:0.5rem;flex-wrap:wrap;">' +
              '<span class="badge ' + sevClass + '">' + escapeHtml(a.severity_label) + "</span>" +
              '<div style="display:flex;align-items:center;gap:0.35rem;">' +
              '<span class="feed-time">' + escapeHtml(a.created_display) + "</span>" +
              deleteBtn +
              "</div>" +
              "</div>" +
              '<div class="feed-title">' + escapeHtml(a.title) + "</div>" +
              '<div class="feed-body">' + escapeHtml(a.message) + "</div>" +
              "</div>"
            );
          })
          .join("");
      }
    }

    const auditFeed = document.getElementById("recent-audit-feed");
    if (auditFeed) {
      if (!data.recent_audit.length) {
        auditFeed.innerHTML = '<p class="feed-body">No recorded audit events yet.</p>';
      } else {
        auditFeed.innerHTML = data.recent_audit
          .map(function (log) {
            const resClass = log.result === "accepted" ? "badge-success" : "badge-danger";
            return (
              '<div class="feed-item">' +
              '<div style="display:flex;justify-content:space-between;align-items:center;gap:0.4rem;">' +
              '<span class="badge ' + resClass + '">' + escapeHtml(log.result.toUpperCase()) + "</span>" +
              '<span class="feed-time">' + escapeHtml(log.created_display) + "</span>" +
              "</div>" +
              '<div class="feed-title mono" style="font-size:0.78rem;">' +
              escapeHtml(log.action) + " · " + escapeHtml(log.target_id) +
              "</div>" +
              '<div class="feed-body">' +
              escapeHtml(log.actor_username) + " (" + escapeHtml(log.actor_role) + ") — " + escapeHtml(log.reason) +
              "</div>" +
              "</div>"
            );
          })
          .join("");
      }
    }
  }

  function renderShiftCard(s) {
    const statusBadge =
      s.status === "cancelled"
        ? '<span class="badge badge-danger">Cancelled</span>'
        : s.status === "draft"
        ? '<span class="badge badge-neutral">Draft</span>'
        : s.vacancies === 0
        ? '<span class="badge badge-danger">Full</span>'
        : '<span class="badge badge-success">' + escapeHtml(s.vacancies) + " Open</span>";

    let actionBtn = "";
    if (s.my_signup_status === "confirmed") {
      actionBtn =
        '<span class="badge badge-success">Confirmed (' + escapeHtml(s.my_signup_code) + ")</span>" +
        '<button type="button" class="btn btn-danger btn-sm js-withdraw-btn" data-signup-code="' + escapeHtml(s.my_signup_code) + '">Withdraw</button>';
    } else if (s.my_signup_status === "pending") {
      actionBtn =
        '<span class="badge badge-warning">Pending Approval</span>' +
        '<button type="button" class="btn btn-danger btn-sm js-withdraw-btn" data-signup-code="' + escapeHtml(s.my_signup_code) + '">Withdraw</button>';
    } else if (s.status !== "published") {
      actionBtn = '<span class="badge badge-neutral">' + escapeHtml(s.status_label) + "</span>";
    } else if (s.clashing_shift_code) {
      actionBtn =
        '<span class="badge badge-warning">Overlaps ' + escapeHtml(s.clashing_shift_code) + "</span>" +
        '<button type="button" class="btn btn-secondary btn-sm js-signup-btn" data-shift-code="' + escapeHtml(s.code) + '">Sign Up</button>';
    } else if (!s.role_eligible) {
      actionBtn =
        '<span class="badge badge-warning">Role Approval Needed</span>' +
        '<button type="button" class="btn btn-secondary btn-sm js-signup-btn" data-shift-code="' + escapeHtml(s.code) + '">Sign Up</button>';
    } else if (s.vacancies === 0) {
      actionBtn = '<button type="button" class="btn btn-secondary btn-sm" disabled>No Seats</button>';
    } else {
      const label = s.requires_signup_approval ? "Request Seat" : "Sign Up";
      actionBtn =
        '<button type="button" class="btn btn-primary btn-sm js-signup-btn" data-shift-code="' + escapeHtml(s.code) + '">' + label + "</button>";
    }

    const detailLink = '<a class="btn btn-secondary btn-sm" href="/shifts/' + encodeURIComponent(s.code) + '/">Details</a>';
    const progressClass = s.vacancies === 0 ? "progress-fill full" : "progress-fill";

    return (
      '<article class="shift-card" data-shift-code="' + escapeHtml(s.code) + '">' +
      '<div class="shift-card-top">' +
      "<div>" +
      '<div style="display:flex;align-items:center;gap:0.45rem;flex-wrap:wrap;">' +
      '<span class="shift-code">' + escapeHtml(s.code) + "</span>" +
      '<span class="badge badge-neutral">' + escapeHtml(s.zone_code) + " · " + escapeHtml(s.zone_name) + "</span>" +
      '<span class="badge badge-info">' + escapeHtml(s.required_role_label) + "</span>" +
      "</div>" +
      '<h3 class="shift-title"><a href="/shifts/' + encodeURIComponent(s.code) + '/">' + escapeHtml(s.title) + "</a></h3>" +
      '<div class="shift-meta">' +
      "<span>" + escapeHtml(s.event_code) + " · " + escapeHtml(s.event_title) + "</span>" +
      '<span class="mono">' + escapeHtml(s.date_display) + " | " + escapeHtml(s.time_display) + "</span>" +
      "</div>" +
      "</div>" +
      statusBadge +
      "</div>" +
      '<div class="shift-capacity-row">' +
      '<div class="progress-wrap">' +
      '<div style="display:flex;justify-content:space-between;font-size:0.78rem;color:var(--text-secondary);">' +
      '<span>Assigned: <strong class="mono">' + escapeHtml(s.confirmed_count) + " / " + escapeHtml(s.capacity) + "</strong>" +
      (s.pending_count > 0 ? ' · <span class="mono">' + escapeHtml(s.pending_count) + " pending</span>" : "") +
      "</span>" +
      '<span class="mono">' + escapeHtml(s.vacancies) + " left</span>" +
      "</div>" +
      '<div class="progress-track"><div class="' + progressClass + '" style="width:' + escapeHtml(s.fill_pct) + '%"></div></div>' +
      "</div>" +
      '<div class="shift-actions">' + actionBtn + detailLink + "</div>" +
      "</div>" +
      "</article>"
    );
  }

  function isInteracting() {
    const active = document.activeElement;
    if (active && ["INPUT", "TEXTAREA", "SELECT"].includes(active.tagName)) return true;
    if (document.querySelector("dialog[open]")) return true;
    return false;
  }

  async function fetchLiveState(forceRender) {
    const pill = document.getElementById("sync-pill");
    if (!pill) return;
    if (syncPaused) {
      setSyncStale("Live sync paused by user.");
      return;
    }
    if (navigator.onLine === false) {
      failureCount = Math.max(failureCount + 1, 2);
      setSyncStale("Browser is offline.");
      return;
    }

    const query = window.location.search || "";
    const url = "/api/live-state/" + query;

    try {
      const response = await fetch(url, {
        method: "GET",
        credentials: "same-origin",
        headers: { Accept: "application/json" },
        cache: "no-store",
      });

      if (!response.ok) throw new Error("HTTP " + response.status);
      const data = await response.json();
      if (!data.ok) throw new Error(data.message || "Sync rejected");

      failureCount = 0;
      const changed = lastRevision !== null && data.revision !== lastRevision;
      lastRevision = data.revision;
      lastSuccessTime = data.server_time_display;

      updateSyncIndicator("live", data.server_time_display, data.revision);
      renderGlobalAnnouncements(data.announcements);

      if (document.getElementById("shift-list")) {
        if (changed || forceRender) renderDashboardPayload(data);
      } else if (changed && !isInteracting()) {
        window.location.reload();
      }
    } catch (_) {
      failureCount += 1;
      if (failureCount >= 2) {
        setSyncStale("Unable to reach VolunteerConnect live endpoint.");
      } else {
        updateSyncIndicator("reconnecting", lastSuccessTime || "--:--:--", lastRevision);
      }
    }
  }

  function initLiveSync() {
    const pill = document.getElementById("sync-pill");
    if (!pill) return;

    const initialRev = pill.getAttribute("data-initial-rev");
    if (initialRev) lastRevision = Number(initialRev);
    const initialTime = document.getElementById("sync-time");
    if (initialTime && initialTime.textContent) lastSuccessTime = initialTime.textContent.trim();

    const toggleBtn = document.getElementById("sync-toggle-btn");
    if (toggleBtn) {
      toggleBtn.addEventListener("click", function () {
        syncPaused = !syncPaused;
        if (!syncPaused) {
          failureCount = 0;
          fetchLiveState(true);
        } else {
          setSyncStale("Live sync paused.");
        }
      });
    }

    const retryBtn = document.getElementById("sync-retry-btn");
    if (retryBtn) {
      retryBtn.addEventListener("click", function () {
        syncPaused = false;
        failureCount = 0;
        fetchLiveState(true);
      });
    }

    window.addEventListener("offline", function () {
      failureCount = 2;
      setSyncStale("Browser connection went offline.");
    });
    window.addEventListener("online", function () {
      if (!syncPaused) {
        failureCount = 0;
        fetchLiveState(true);
      }
    });
    document.addEventListener("visibilitychange", function () {
      if (!document.hidden && !syncPaused) fetchLiveState(true);
    });

    setInterval(function () {
      fetchLiveState(false);
    }, POLL_INTERVAL_MS);
  }

  /* ---------------- Delegated Actions & API Forms ---------------- */
  function initActions() {
    let pendingDeleteFn = null;
    const confirmDlg = document.getElementById("modal-confirm-delete");
    const confirmTitle = document.getElementById("confirm-delete-title");
    const confirmBody = document.getElementById("confirm-delete-body");
    const confirmBtn = document.getElementById("confirm-delete-submit");

    function openDeleteConfirmation(title, message, onConfirm) {
      if (!confirmDlg || !confirmBtn || typeof confirmDlg.showModal !== "function") {
        onConfirm(null);
        return;
      }
      pendingDeleteFn = onConfirm;
      if (confirmTitle) confirmTitle.textContent = title;
      if (confirmBody) confirmBody.textContent = message;
      confirmDlg.showModal();
    }

    if (confirmBtn) {
      confirmBtn.addEventListener("click", async function () {
        if (!pendingDeleteFn) return;
        const fn = pendingDeleteFn;
        pendingDeleteFn = null;
        await fn(confirmBtn);
      });
    }

    document.addEventListener("click", async function (event) {
      const delUserBtn = event.target.closest(".js-delete-user-btn");
      if (delUserBtn) {
        const userCode = delUserBtn.getAttribute("data-user-code");
        const userLabel = delUserBtn.getAttribute("data-user-label") || userCode;
        openDeleteConfirmation(
          "Delete User Account",
          "Permanently delete user " + userLabel + " (" + userCode + ")? Any active shift signups for this user will be freed while historical shifts and events stay preserved.",
          async function (trigger) {
            const res = await vcPost(
              "/api/admin/users/" + encodeURIComponent(userCode) + "/delete/",
              {},
              trigger || delUserBtn
            );
            if (confirmDlg && confirmDlg.open) confirmDlg.close();
            if (res.ok) {
              showToast("Account " + userCode + " permanently deleted.", "success");
              setTimeout(function () { window.location.reload(); }, 250);
            }
          }
        );
        return;
      }

      const delAnnBtn = event.target.closest(".js-delete-announcement-btn");
      if (delAnnBtn) {
        const annCode = delAnnBtn.getAttribute("data-ann-code");
        const annTitle = delAnnBtn.getAttribute("data-ann-title") || annCode;
        openDeleteConfirmation(
          "Delete Announcement",
          'Delete notice "' + annTitle + '" (' + annCode + ')? It will be removed from all portals live.',
          async function (trigger) {
            const res = await vcPost(
              "/api/announcements/" + encodeURIComponent(annCode) + "/delete/",
              {},
              trigger || delAnnBtn
            );
            if (confirmDlg && confirmDlg.open) confirmDlg.close();
            if (res.ok) {
              showToast("Announcement " + annCode + " deleted.", "success");
              if (document.getElementById("shift-list")) {
                fetchLiveState(true);
              } else {
                setTimeout(function () { window.location.reload(); }, 250);
              }
            }
          }
        );
        return;
      }

      const pwdBtn = event.target.closest(".js-toggle-password");
      if (pwdBtn) {
        const input = pwdBtn.parentElement ? pwdBtn.parentElement.querySelector("input") : null;
        if (input) {
          const showing = input.type === "text";
          input.type = showing ? "password" : "text";
          pwdBtn.textContent = showing ? "Show" : "Hide";
        }
        return;
      }

      const signupBtn = event.target.closest(".js-signup-btn");
      if (signupBtn) {
        const shiftCode = signupBtn.getAttribute("data-shift-code");
        const res = await vcPost("/api/signups/create/", { shift_code: shiftCode }, signupBtn);
        if (res.ok) {
          showToast(
            "Signup " + res.data.signup.code + " (" + res.data.signup.status + ") recorded for " + shiftCode + ".",
            "success"
          );
          if (document.getElementById("shift-list")) fetchLiveState(true);
          else window.location.reload();
        }
        return;
      }

      const withdrawBtn = event.target.closest(".js-withdraw-btn");
      if (withdrawBtn) {
        const signupCode = withdrawBtn.getAttribute("data-signup-code");
        const res = await vcPost("/api/signups/" + encodeURIComponent(signupCode) + "/withdraw/", {}, withdrawBtn);
        if (res.ok) {
          showToast("Signup " + signupCode + " withdrawn; seat updated.", "success");
          if (document.getElementById("shift-list")) fetchLiveState(true);
          else window.location.reload();
        }
        return;
      }

      const reviewBtn = event.target.closest(".js-review-btn");
      if (reviewBtn) {
        const signupCode = reviewBtn.getAttribute("data-signup-code");
        const decision = reviewBtn.getAttribute("data-decision");
        const expectedVersion = reviewBtn.getAttribute("data-version");
        const res = await vcPost(
          "/api/signups/" + encodeURIComponent(signupCode) + "/review/",
          { decision: decision, expected_version: expectedVersion },
          reviewBtn
        );
        if (res.ok) {
          showToast("Signup " + signupCode + " " + decision + "d.", "success");
          window.location.reload();
        }
        return;
      }

      const attBtn = event.target.closest(".js-att-btn");
      if (attBtn) {
        const signupCode = attBtn.getAttribute("data-signup-code");
        const status = attBtn.getAttribute("data-status");
        const res = await vcPost(
          "/api/attendance/" + encodeURIComponent(signupCode) + "/mark/",
          { status: status },
          attBtn
        );
        if (res.ok) {
          showToast("Attendance updated cleanly.", "success");
          window.location.reload();
        }
        return;
      }
    });

    document.querySelectorAll("form.js-api-form").forEach(function (form) {
      form.addEventListener("submit", async function (event) {
        event.preventDefault();
        const submitBtn = form.querySelector('button[type="submit"]');
        const actionUrl = form.getAttribute("action");
        const fd = new FormData(form);
        const payload = {};

        fd.forEach(function (value, key) {
          if (key === "csrfmiddlewaretoken") return;
          if (Object.prototype.hasOwnProperty.call(payload, key)) {
            if (!Array.isArray(payload[key])) payload[key] = [payload[key]];
            payload[key].push(value);
          } else {
            payload[key] = value;
          }
        });

        form.querySelectorAll('input[type="checkbox"][data-bool="true"]').forEach(function (cb) {
          payload[cb.name] = cb.checked;
        });

        form.querySelectorAll("[data-array-group]").forEach(function (group) {
          const name = group.getAttribute("data-array-group");
          payload[name] = Array.from(group.querySelectorAll('input[type="checkbox"]:checked')).map(function (c) {
            return c.value;
          });
        });

        const res = await vcPost(actionUrl, payload, submitBtn);
        if (res.ok) {
          const dlg = form.closest("dialog");
          if (dlg) dlg.close();
          showToast(form.getAttribute("data-success-msg") || "Changes saved cleanly.", "success");
          setTimeout(function () {
            window.location.reload();
          }, 300);
        }
      });
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    initTheme();
    initCsrfResilience();
    initPortalChoiceAndDemoLogin();
    initTabs();
    initModals();
    initLiveSync();
    initActions();
  });
})();
