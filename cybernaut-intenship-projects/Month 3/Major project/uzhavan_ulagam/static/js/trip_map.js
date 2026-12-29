/* Bundled Leaflet + OpenStreetMap (with automatic CARTO Voyager tile fallback).
   Uses custom inline DivIcons so zero external marker PNG 404s can ever occur. */
(function () {
  function getCsrf() {
    var m = document.cookie.match(/csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : "";
  }

  function makeIcon(emoji, bg) {
    return L.divIcon({
      className: "uu-map-pin",
      html:
        '<div style="background:' + bg + ';color:#fff;width:36px;height:36px;border-radius:50%;' +
        'display:flex;align-items:center;justify-content:center;border:3px solid #fff;' +
        'box-shadow:0 4px 12px rgba(0,0,0,0.35);font-size:17px;line-height:1;">' + emoji + '</div>',
      iconSize: [36, 36],
      iconAnchor: [18, 18],
      popupAnchor: [0, -18],
    });
  }

  function attachTiles(map) {
    var osm = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: "&copy; OpenStreetMap",
    });
    var carto = L.tileLayer("https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png", {
      maxZoom: 19,
      subdomains: "abcd",
      attribution: "&copy; OpenStreetMap &copy; CARTO",
    });
    var fellBack = false;
    osm.on("tileerror", function () {
      if (fellBack) return;
      fellBack = true;
      if (map.hasLayer(osm)) map.removeLayer(osm);
      carto.addTo(map);
    });
    osm.addTo(map);
  }

  function readJson(id) {
    var node = document.getElementById(id);
    if (!node) return null;
    try {
      return JSON.parse(node.textContent);
    } catch (e) {
      return null;
    }
  }

  function forceResize(map) {
    setTimeout(function () { map.invalidateSize(); }, 150);
    setTimeout(function () { map.invalidateSize(); }, 600);
  }

  // 1. Transport Directory Overview Map
  window.initTransportDirectoryMap = function (points) {
    var el = document.getElementById("uu-dir-map");
    if (!el) return;
    if (el._leaflet_id) {
      if (el._uuMap) el._uuMap.invalidateSize();
      return;
    }
    if (typeof L === "undefined") {
      el.innerHTML = '<div style="padding:2rem;text-align:center;">Map library failed to load. Please refresh (Ctrl+Shift+R).</div>';
      return;
    }
    if (!points) points = readJson("uu-dir-data") || [];

    var map = L.map(el, { scrollWheelZoom: false }).setView([11.0168, 76.9558], 11);
    el._uuMap = map;
    attachTiles(map);

    var bounds = [];
    points.forEach(function (p) {
      if (isNaN(p.lat) || isNaN(p.lng)) return;
      var vehicleText = (p.vehicles || [])
        .map(function (v) { return v.number + " (" + v.type + ")"; })
        .join("<br>");
      L.marker([p.lat, p.lng], { icon: makeIcon("🚚", "#1b5e36") })
        .addTo(map)
        .bindPopup(
          "<strong>" + p.name + "</strong>" +
          "<br>Tel: " + p.phone +
          "<br>" + p.area +
          (vehicleText ? "<br>" + vehicleText : "")
        );
      bounds.push([p.lat, p.lng]);
    });

    if (bounds.length === 1) {
      map.setView(bounds[0], 13);
    } else if (bounds.length > 1) {
      map.fitBounds(bounds, { padding: [45, 45], maxZoom: 13 });
    }
    forceResize(map);
  };

  // 2. Live Trip Detail Map (GPS + Simulate Demo + Polling)
  window.initTripMap = function (cfg) {
    var el = document.getElementById("uu-trip-map");
    if (!el) return;
    if (el._leaflet_id) {
      if (el._uuMap) el._uuMap.invalidateSize();
      return;
    }
    if (typeof L === "undefined") {
      el.innerHTML = '<div style="padding:2rem;text-align:center;">Map library failed to load. Please refresh (Ctrl+Shift+R).</div>';
      return;
    }
    if (!cfg) cfg = readJson("uu-trip-data");
    if (!cfg) return;

    var map = L.map(el, { scrollWheelZoom: false }).setView(cfg.current, 12);
    el._uuMap = map;
    attachTiles(map);

    L.marker(cfg.pickup, { icon: makeIcon("🌾", "#15803d") }).addTo(map).bindPopup("<strong>Pickup:</strong> " + cfg.pickupArea);
    L.marker(cfg.drop, { icon: makeIcon("📍", "#b91c1c") }).addTo(map).bindPopup("<strong>Drop:</strong> " + cfg.dropArea);
    L.polyline([cfg.pickup, cfg.drop], { color: "#1b5e36", weight: 4, dashArray: "8, 6" }).addTo(map);
    var vehicleMarker = L.marker(cfg.current, { icon: makeIcon("🚚", "#0f172a") }).addTo(map);
    map.fitBounds([cfg.pickup, cfg.drop], { padding: [50, 50], maxZoom: 14 });
    forceResize(map);

    var msgEl = document.getElementById("uu-gps-msg");

    function sendPing(lat, lng, source) {
      return fetch("/transport/trips/" + cfg.tripId + "/ping/", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRFToken": getCsrf() },
        credentials: "same-origin",
        body: JSON.stringify({ lat: lat.toFixed(6), lng: lng.toFixed(6), source: source }),
      }).then(function (r) { return r.json(); });
    }

    var gpsBtn = document.getElementById("uu-btn-gps");
    if (gpsBtn) {
      gpsBtn.addEventListener("click", function () {
        if (!navigator.geolocation) {
          if (msgEl) msgEl.textContent = "GPS not supported in this browser.";
          return;
        }
        navigator.geolocation.getCurrentPosition(
          function (pos) {
            var lat = pos.coords.latitude;
            var lng = pos.coords.longitude;
            vehicleMarker.setLatLng([lat, lng]);
            map.panTo([lat, lng]);
            sendPing(lat, lng, "gps").then(function () {
              if (msgEl) msgEl.textContent = "Live GPS sent: " + lat.toFixed(4) + ", " + lng.toFixed(4);
            });
          },
          function () {
            if (msgEl) msgEl.textContent = "Location permission denied. Try Simulate trip instead.";
          }
        );
      });
    }

    var simBtn = document.getElementById("uu-btn-simulate");
    if (simBtn) {
      simBtn.addEventListener("click", function () {
        simBtn.disabled = true;
        var steps = 8;
        var i = 0;
        var timer = setInterval(function () {
          i++;
          var t = i / steps;
          var lat = cfg.pickup[0] + (cfg.drop[0] - cfg.pickup[0]) * t;
          var lng = cfg.pickup[1] + (cfg.drop[1] - cfg.pickup[1]) * t;
          vehicleMarker.setLatLng([lat, lng]);
          map.panTo([lat, lng]);
          sendPing(lat, lng, "simulation");
          if (msgEl) msgEl.textContent = "Simulating step " + i + "/" + steps + "...";
          if (i >= steps) {
            clearInterval(timer);
            simBtn.disabled = false;
            if (msgEl) msgEl.textContent = "Simulation reached drop point!";
          }
        }, 1200);
      });
    }

    setInterval(function () {
      fetch("/transport/trips/" + cfg.tripId + "/state/", { credentials: "same-origin", cache: "no-store" })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (data) {
          if (!data || !data.ok) return;
          vehicleMarker.setLatLng([data.lat, data.lng]);
          var stEl = document.getElementById("uu-trip-status-badge");
          if (stEl && data.status_display) stEl.textContent = data.status_display;
        })
        .catch(function () {});
    }, 5000);
  };
})();
