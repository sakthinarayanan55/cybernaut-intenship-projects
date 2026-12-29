/* Assign a unique UUID idempotency key to forms protecting against double clicks. */
(function () {
  function genKey() {
    if (window.crypto && window.crypto.randomUUID) {
      return window.crypto.randomUUID();
    }
    return "uu-" + Date.now() + "-" + Math.random().toString(16).slice(2);
  }

  document.addEventListener("DOMContentLoaded", function () {
    var inputs = document.querySelectorAll("input[name='idempotency_key']");
    for (var i = 0; i < inputs.length; i++) {
      if (!inputs[i].value) {
        inputs[i].value = genKey();
      }
    }
  });
})();
