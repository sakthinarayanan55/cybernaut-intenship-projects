/* Sun/Moon theme switch with localStorage persistence.
   Initial theme is already applied in <head> before CSS paints (no white flash). */
(function () {
  function getTheme() {
    return document.documentElement.getAttribute("data-theme") || "light";
  }

  function updateButton(btn) {
    if (!btn) return;
    var isDark = getTheme() === "dark";
    btn.setAttribute("aria-pressed", isDark ? "true" : "false");
    var sun = btn.querySelector(".icon-sun");
    var moon = btn.querySelector(".icon-moon");
    if (sun && moon) {
      sun.style.display = isDark ? "inline" : "none";
      moon.style.display = isDark ? "none" : "inline";
    }
  }

  function setTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    try {
      localStorage.setItem("uu_theme", theme);
    } catch (e) {
      // Ignore storage errors in private mode
    }
    updateButton(document.getElementById("uu-theme-toggle"));
  }

  document.addEventListener("DOMContentLoaded", function () {
    var btn = document.getElementById("uu-theme-toggle");
    updateButton(btn);
    if (btn) {
      btn.addEventListener("click", function () {
        setTheme(getTheme() === "dark" ? "light" : "dark");
      });
    }
  });
})();
