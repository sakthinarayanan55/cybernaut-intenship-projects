/* Client-side live preview + automatic compression (max 800px JPEG) before DB upload.
   Works identically on Vercel serverless + Neon PostgreSQL with zero disk writes. */
(function () {
  function attach(input) {
    var key = input.getAttribute("data-photo-input");
    var hidden = document.querySelector("[data-photo-hidden='" + key + "']");
    var preview = document.querySelector("[data-photo-preview='" + key + "']");
    var statusEl = document.querySelector("[data-photo-status='" + key + "']");

    input.addEventListener("change", function () {
      var file = input.files && input.files[0];
      if (!file) {
        if (hidden) hidden.value = "";
        return;
      }
      var reader = new FileReader();
      reader.onload = function (ev) {
        var img = new Image();
        img.onload = function () {
          var maxDim = 800;
          var w = img.width;
          var h = img.height;
          if (w > maxDim || h > maxDim) {
            if (w >= h) {
              h = Math.round((h * maxDim) / w);
              w = maxDim;
            } else {
              w = Math.round((w * maxDim) / h);
              h = maxDim;
            }
          }
          var canvas = document.createElement("canvas");
          canvas.width = w;
          canvas.height = h;
          var ctx = canvas.getContext("2d");
          ctx.drawImage(img, 0, 0, w, h);
          var compressed = canvas.toDataURL("image/jpeg", 0.80);
          if (hidden) hidden.value = compressed;
          if (preview) {
            preview.src = compressed;
            preview.style.display = "block";
          }
          if (statusEl) {
            var kb = Math.round((compressed.length * 0.75) / 1024);
            statusEl.textContent = "Ready (" + w + "x" + h + ", ~" + kb + " KB)";
          }
        };
        img.src = ev.target.result;
      };
      reader.readAsDataURL(file);
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    var inputs = document.querySelectorAll("[data-photo-input]");
    for (var i = 0; i < inputs.length; i++) {
      attach(inputs[i]);
    }
  });
})();
