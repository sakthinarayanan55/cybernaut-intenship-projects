/* Live bilingual countdown badges for listing expiry (reads data-expires ISO timestamp). */
(function () {
  function isTamil() {
    var lang = (document.documentElement.lang || "en").toLowerCase();
    return lang.indexOf("ta") === 0;
  }

  function formatRemaining(ms) {
    var ta = isTamil();
    if (ms <= 0) {
      return ta ? "காலாவதியானது" : "Expired";
    }
    var totalSec = Math.floor(ms / 1000);
    var days = Math.floor(totalSec / 86400);
    var hours = Math.floor((totalSec % 86400) / 3600);
    var mins = Math.floor((totalSec % 3600) / 60);
    if (days > 0) {
      return ta ? (days + " நா " + hours + " ம") : (days + "d " + hours + "h left");
    }
    if (hours > 0) {
      return ta ? (hours + " ம " + mins + " நி") : (hours + "h " + mins + "m left");
    }
    var secs = totalSec % 60;
    return ta ? (mins + " நி " + secs + " வி") : (mins + "m " + secs + "s left");
  }

  function tick() {
    var now = Date.now();
    var nodes = document.querySelectorAll("[data-expires]");
    for (var i = 0; i < nodes.length; i++) {
      var el = nodes[i];
      var exp = Date.parse(el.getAttribute("data-expires"));
      if (!isNaN(exp)) {
        el.textContent = formatRemaining(exp - now);
      }
    }
  }

  document.addEventListener("DOMContentLoaded", function () {
    tick();
    if (document.querySelector("[data-expires]")) {
      setInterval(tick, 1000);
    }
  });
})();
