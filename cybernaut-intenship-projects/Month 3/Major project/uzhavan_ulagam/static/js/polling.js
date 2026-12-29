/* 5-second live polling with "Last updated" timestamp & disconnected/stale warning banner. */
(function () {
  var POLL_MS = 5000;
  var STALE_MS = 10500;
  var lastOk = Date.now();

  function isTamil() {
    return (document.documentElement.lang || "en").toLowerCase().indexOf("ta") === 0;
  }

  function formatTime(d) {
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }

  function updateUI(ok, data) {
    var dot = document.getElementById("uu-live-dot");
    var text = document.getElementById("uu-live-text");
    var warn = document.getElementById("uu-stale-banner");
    var ta = isTamil();

    if (ok && data) {
      lastOk = Date.now();
      if (dot) dot.className = "uu-live-dot is-ok";
      if (text) {
        text.textContent = (ta ? "புதுப்பிக்கப்பட்டது: " : "Updated: ") + formatTime(new Date());
      }
      if (warn) warn.style.display = "none";

      // Update live counters if present on page
      var map = {
        "live-market-count": data.market_count,
        "live-waste-count": data.waste_count,
        "live-manure-count": data.manure_count,
        "live-alerts-count": data.unread_alerts,
      };
      for (var id in map) {
        var el = document.getElementById(id);
        if (el && map[id] !== undefined) el.textContent = map[id];
      }
    } else if (Date.now() - lastOk > STALE_MS) {
      if (dot) dot.className = "uu-live-dot is-offline";
      if (text) text.textContent = ta ? "இணைப்பு துண்டிக்கப்பட்டது" : "Disconnected / old data";
      if (warn) warn.style.display = "block";
    }
  }

  function poll() {
    fetch("/api/poll/", { credentials: "same-origin", cache: "no-store" })
      .then(function (res) {
        if (!res.ok) throw new Error("HTTP " + res.status);
        return res.json();
      })
      .then(function (data) {
        updateUI(true, data);
      })
      .catch(function () {
        updateUI(false, null);
      });
  }

  document.addEventListener("DOMContentLoaded", function () {
    if (!document.getElementById("uu-live-text")) return;
    poll();
    setInterval(poll, POLL_MS);
    setInterval(function () {
      if (Date.now() - lastOk > STALE_MS) updateUI(false, null);
    }, 2500);
  });
})();
