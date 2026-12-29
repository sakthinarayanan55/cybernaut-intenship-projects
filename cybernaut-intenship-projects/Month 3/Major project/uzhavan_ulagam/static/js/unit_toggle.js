/* Display-only unit toggle between ₹/kg and ₹/quintal (1 quintal = 100 kg). */
(function () {
  function isTamil() {
    return (document.documentElement.lang || "en").toLowerCase().indexOf("ta") === 0;
  }

  function applyUnit(unit) {
    var ta = isTamil();
    var btns = document.querySelectorAll("[data-unit-btn]");
    for (var i = 0; i < btns.length; i++) {
      btns[i].classList.toggle("is-active", btns[i].getAttribute("data-unit-btn") === unit);
    }

    var prices = document.querySelectorAll("[data-price-kg]");
    for (var j = 0; j < prices.length; j++) {
      var p = parseFloat(prices[j].getAttribute("data-price-kg"));
      if (isNaN(p)) continue;
      if (unit === "quintal") {
        var q = Math.round(p * 100);
        prices[j].textContent = "₹" + q.toLocaleString("en-IN") + (ta ? "/குவிண்டால்" : "/quintal");
      } else {
        prices[j].textContent = "₹" + p.toFixed(0) + (ta ? "/கிலோ" : "/kg");
      }
    }

    var qtys = document.querySelectorAll("[data-qty-kg]");
    for (var k = 0; k < qtys.length; k++) {
      var kg = parseFloat(qtys[k].getAttribute("data-qty-kg"));
      if (isNaN(kg)) continue;
      if (unit === "quintal") {
        qtys[k].textContent = (kg / 100).toFixed(2) + (ta ? " குவிண்டால்" : " quintals");
      } else {
        qtys[k].textContent = kg.toFixed(kg % 1 === 0 ? 0 : 1) + (ta ? " கிலோ" : " kg");
      }
    }

    try {
      localStorage.setItem("uu_unit", unit);
    } catch (e) {}
  }

  document.addEventListener("DOMContentLoaded", function () {
    var btns = document.querySelectorAll("[data-unit-btn]");
    if (!btns.length) return;
    var saved = "kg";
    try {
      saved = localStorage.getItem("uu_unit") || "kg";
    } catch (e) {}
    applyUnit(saved);

    for (var i = 0; i < btns.length; i++) {
      btns[i].addEventListener("click", function () {
        applyUnit(this.getAttribute("data-unit-btn"));
      });
    }
  });
})();
