/* Uzhavan Mini AI — Futuristic Conversational Console (Tamil + English + Tanglish).
   - Multi-turn chat thread with user & AI bubbles, "Understood:" intent badge, live DB cards,
     follow-up suggestion chips, typing dots, animated waveform, copy reply, & full TTS voice.
   - NEVER auto-redirects: waits for the user to click the page button. */
(function () {
  var SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;

  function isTamilPage() {
    return (document.documentElement.lang || "en").toLowerCase().indexOf("ta") === 0;
  }

  function speakText(text, langCode, enabled, onState, onDone) {
    if (!enabled || !("speechSynthesis" in window) || !text) {
      if (onDone) onDone();
      return;
    }
    try {
      window.speechSynthesis.cancel();
      var u = new SpeechSynthesisUtterance(text);
      u.lang = langCode;
      u.rate = 0.98;
      u.onstart = function () { if (onState) onState("speaking"); };
      u.onend = function () { if (onDone) onDone(); };
      u.onerror = function () { if (onDone) onDone(); };
      window.speechSynthesis.speak(u);
    } catch (e) {
      if (onDone) onDone();
    }
  }

  document.addEventListener("DOMContentLoaded", function () {
    var openBtn = document.getElementById("uu-voice-btn");
    var modal = document.getElementById("uu-voice-modal");
    var closeBtn = document.getElementById("uu-voice-close");
    var clearBtn = document.getElementById("uu-ai-clear");
    var startBtn = document.getElementById("uu-voice-start");
    var ttsBtn = document.getElementById("uu-voice-tts");
    var textForm = document.getElementById("uu-voice-form");
    var textInput = document.getElementById("uu-voice-input");
    var heardEl = document.getElementById("uu-voice-heard");
    var statusEl = document.getElementById("uu-voice-status");
    var waveEl = document.getElementById("uu-ai-wave");
    var threadEl = document.getElementById("uu-ai-thread");
    var langBtns = document.querySelectorAll("[data-voice-lang]");
    var quickChips = document.querySelectorAll("[data-voice-cmd]");
    if (!openBtn || !modal || !threadEl) return;

    var welcomeHtml = threadEl.innerHTML;
    var recLang = isTamilPage() ? "ta-IN" : "en-IN";
    var ttsOn = true;
    var recognition = null;
    var listening = false;

    var AI_UI_TEXT = {
      en: {
        title: "Uzhavan Mini AI",
        sub: "Ask easily by voice or text",
        clear: "Clear",
        welcomeTitle: "Vanakkam! Ask me anything.",
        welcomeBody: "Tap a button below, press the mic, or type your question.",
        placeholder: "Ask in Tamil, English, or Tanglish...",
        send: "Send",
        ready: "Ready",
        chips: {
          motors: ["My Motors", "How many motors are running on my land?"],
          tomato: ["Tomato price", "Tomato price?"],
          cheapest: ["Cheapest", "Cheapest veg?"],
          transport: ["Transport", "Transport lowest rate?"],
          waste: ["Wastage stock", "Wastage stock?"],
          manure: ["Manure price", "Manure price?"],
          summary: ["Summary", "Site summary"]
        }
      },
      ta: {
        title: "உழவன் மினி AI",
        sub: "குரல் அல்லது எழுத்து மூலம் எளிதாகக் கேளுங்கள்",
        clear: "அழி",
        welcomeTitle: "வணக்கம்! எது வேண்டுமானாலும் கேளுங்கள்.",
        welcomeBody: "கீழே உள்ள பொத்தானைத் தட்டவும், மைக் அழுத்தவும் அல்லது தட்டச்சு செய்யவும்.",
        placeholder: "தமிழ், ஆங்கிலம் அல்லது தங்கிலீஷில் கேளுங்கள்...",
        send: "அனுப்பு",
        ready: "தமிழ் தயார்",
        chips: {
          motors: ["என் மோட்டார்கள்", "என் நிலத்தில் எத்தனை மோட்டார்கள் இயங்குகின்றன?"],
          tomato: ["தக்காளி விலை", "தக்காளி விலை என்ன?"],
          cheapest: ["குறைந்த விலை", "கம்மியான விலை எது?"],
          transport: ["போக்குவரத்து", "போக்குவரத்து வாடகை எவ்வளவு?"],
          waste: ["கழிவு இருப்பு", "கழிவு இருப்பு எவ்வளவு?"],
          manure: ["உரம் விலை", "இயற்கை உரம் விலை என்ன?"],
          summary: ["சுருக்கம்", "மொத்த விவரம்"]
        }
      }
    };

    function applyConsoleLang() {
      var pack = AI_UI_TEXT[shortLang()];
      var t = document.getElementById("uu-ai-title");
      var s = document.getElementById("uu-ai-sub");
      var wt = document.getElementById("uu-ai-welcome-title");
      var wb = document.getElementById("uu-ai-welcome-body");
      var sd = document.getElementById("uu-ai-send");
      if (t) t.textContent = pack.title;
      if (s) s.textContent = pack.sub;
      if (clearBtn) clearBtn.textContent = pack.clear;
      if (wt) wt.textContent = pack.welcomeTitle;
      if (wb) wb.textContent = pack.welcomeBody;
      if (textInput) textInput.placeholder = pack.placeholder;
      if (sd) sd.textContent = pack.send;
      var liveChips = threadEl.querySelectorAll("[data-chip-key]");
      for (var c = 0; c < liveChips.length; c++) {
        var key = liveChips[c].getAttribute("data-chip-key");
        if (key && pack.chips[key]) {
          liveChips[c].textContent = pack.chips[key][0];
          liveChips[c].setAttribute("data-voice-cmd", pack.chips[key][1]);
        }
      }
      // Keep welcome template (and starter buttons) in sync when user clicks Clear
      var tempDiv = document.createElement("div");
      tempDiv.innerHTML = welcomeHtml;
      var twt = tempDiv.querySelector("#uu-ai-welcome-title");
      var twb = tempDiv.querySelector("#uu-ai-welcome-body");
      if (twt) twt.textContent = pack.welcomeTitle;
      if (twb) twb.textContent = pack.welcomeBody;
      var tStarters = tempDiv.querySelectorAll("[data-chip-key]");
      for (var ts = 0; ts < tStarters.length; ts++) {
        var sk = tStarters[ts].getAttribute("data-chip-key");
        if (sk && pack.chips[sk]) {
          tStarters[ts].textContent = pack.chips[sk][0];
          tStarters[ts].setAttribute("data-voice-cmd", pack.chips[sk][1]);
        }
      }
      welcomeHtml = tempDiv.innerHTML;
    }

    function bindQuickChips() {
      var btns = threadEl.querySelectorAll("[data-voice-cmd]");
      for (var b = 0; b < btns.length; b++) {
        btns[b].onclick = function () {
          askAssistant(this.getAttribute("data-voice-cmd"));
        };
      }
    }

    function shortLang() {
      return recLang.indexOf("ta") === 0 ? "ta" : "en";
    }

    function setVisualState(state, msg) {
      if (waveEl) {
        waveEl.classList.toggle("is-active", state === "listening" || state === "speaking" || state === "thinking");
        waveEl.classList.toggle("is-listening", state === "listening");
      }
      if (startBtn) {
        startBtn.classList.toggle("is-listening", state === "listening");
      }
      if (statusEl && msg !== undefined) {
        statusEl.textContent = msg;
      }
    }

    function syncLangBtns() {
      for (var i = 0; i < langBtns.length; i++) {
        langBtns[i].classList.toggle("is-active", langBtns[i].getAttribute("data-voice-lang") === recLang);
      }
    }

    function scrollBottom() {
      threadEl.scrollTop = threadEl.scrollHeight;
    }

    function appendUserBubble(text) {
      var w = threadEl.querySelector(".uu-ai-welcome");
      if (w) w.remove();
      var b = document.createElement("div");
      b.className = "uu-ai-msg uu-ai-msg-user";
      b.textContent = text;
      threadEl.appendChild(b);
      scrollBottom();
    }

    function appendThinkingBubble() {
      var b = document.createElement("div");
      b.className = "uu-ai-msg uu-ai-msg-bot uu-ai-thinking";
      b.innerHTML = "<span></span><span></span><span></span>";
      threadEl.appendChild(b);
      scrollBottom();
      return b;
    }

    function renderBotBubble(data) {
      var ta = shortLang() === "ta";
      var wrap = document.createElement("div");
      wrap.className = "uu-ai-msg uu-ai-msg-bot";

      // Clear "Understood:" intent badge + Copy button
      var meta = document.createElement("div");
      meta.className = "uu-ai-meta";
      if (data.understood) {
        var pill = document.createElement("span");
        pill.className = "uu-ai-intent-pill" + (data.confidence === "low" ? " is-low" : "");
        pill.textContent = (ta ? "புரிந்தது: " : "Understood: ") + data.understood;
        meta.appendChild(pill);
      }
      var copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.className = "uu-ai-copy";
      copyBtn.textContent = ta ? "நகலெடு" : "Copy";
      copyBtn.addEventListener("click", function () {
        if (navigator.clipboard && data.reply) {
          navigator.clipboard.writeText(data.reply).then(function () {
            copyBtn.textContent = ta ? "நகலானது ✓" : "Copied ✓";
            setTimeout(function () { copyBtn.textContent = ta ? "நகலெடு" : "Copy"; }, 1400);
          }).catch(function () {});
        }
      });
      meta.appendChild(copyBtn);
      wrap.appendChild(meta);

      // Clear answer text
      var replyP = document.createElement("p");
      replyP.className = "uu-ai-reply";
      replyP.textContent = data.reply || "";
      wrap.appendChild(replyP);

      // Structured live data cards
      if (data.cards && data.cards.length) {
        var cardsBox = document.createElement("div");
        cardsBox.className = "uu-ai-cards";
        data.cards.forEach(function (c) {
          var row = document.createElement("div");
          row.className = "uu-ai-stat-row";
          var lbl = document.createElement("span");
          lbl.textContent = c.label;
          var val = document.createElement("strong");
          val.textContent = c.value;
          row.appendChild(lbl);
          row.appendChild(val);
          cardsBox.appendChild(row);
        });
        wrap.appendChild(cardsBox);
      }

      // Click-only navigation / language button (NEVER auto-redirects)
      if (data.lang_action || data.navigate_url) {
        var btn = document.createElement("a");
        btn.className = "uu-btn uu-btn-primary uu-btn-sm uu-btn-block uu-ai-action-btn";
        if (data.lang_action) {
          btn.href = "#lang-switch";
          btn.textContent = (data.action_label || "Switch language") + " →";
          btn.addEventListener("click", function (ev) {
            ev.preventDefault();
            var input = document.querySelector("form[action='/lang/'] input[value='" + data.lang_action + "']");
            if (input && input.form) input.form.submit();
          });
        } else {
          btn.href = data.navigate_url;
          btn.textContent = (data.action_label || (ta ? "பக்கத்தைத் திற" : "Open page")) + " →";
        }
        wrap.appendChild(btn);
      }

      // Smart follow-up suggestion chips
      if (data.follow_ups && data.follow_ups.length) {
        var fuWrap = document.createElement("div");
        fuWrap.className = "uu-ai-followups";
        data.follow_ups.forEach(function (fu) {
          var chip = document.createElement("button");
          chip.type = "button";
          chip.className = "uu-ai-fu-chip";
          chip.textContent = fu.label;
          chip.addEventListener("click", function () {
            askAssistant(fu.q);
          });
          fuWrap.appendChild(chip);
        });
        wrap.appendChild(fuWrap);
      }

      threadEl.appendChild(wrap);
      scrollBottom();
    }

    function askAssistant(queryText) {
      var q = (queryText || "").trim();
      var lang = shortLang();
      if (!q) return;
      if (heardEl) heardEl.textContent = "";
      if (textInput) textInput.value = "";

      appendUserBubble(q);
      var thinking = appendThinkingBubble();
      setVisualState("thinking", lang === "ta" ? "நேரடி தரவை ஆராய்கிறேன்..." : "Analyzing live data...");

      fetch("/api/assistant/?q=" + encodeURIComponent(q) + "&lang=" + lang, {
        credentials: "same-origin",
        cache: "no-store",
      })
        .then(function (r) { return r.json(); })
        .then(function (data) {
          if (thinking && thinking.parentNode) thinking.parentNode.removeChild(thinking);
          renderBotBubble(data);

          if (data.theme_action) {
            document.documentElement.setAttribute("data-theme", data.theme_action);
            try { localStorage.setItem("uu_theme", data.theme_action); } catch (e) {}
          }

          speakText(
            data.reply,
            recLang,
            ttsOn,
            function () {
              setVisualState("speaking", lang === "ta" ? "பேசுகிறது..." : "Speaking...");
            },
            function () {
              setVisualState("idle", (data.navigate_url || data.lang_action)
                ? (lang === "ta" ? "தயார்! திறக்க பொத்தானைக் கிளிக் செய்யவும்." : "Ready! Click button to open page.")
                : (lang === "ta" ? "தயார்" : "Ready"));
            }
          );
        })
        .catch(function () {
          if (thinking && thinking.parentNode) thinking.parentNode.removeChild(thinking);
          setVisualState("idle", lang === "ta" ? "இணைப்புப் பிழை. மீண்டும் முயற்சிக்கவும்." : "Connection error. Please retry.");
        });
    }

    function openModal() {
      modal.classList.add("is-open");
      modal.setAttribute("aria-hidden", "false");
      syncLangBtns();
      applyConsoleLang();
      bindQuickChips();
      setVisualState("idle", shortLang() === "ta" ? "தயார் — பேசவும் அல்லது தட்டச்சு செய்யவும்" : "Ready — speak or type below");
      if (textInput) {
        setTimeout(function () { textInput.focus(); }, 120);
      }
    }

    function closeModal() {
      modal.classList.remove("is-open");
      modal.setAttribute("aria-hidden", "true");
      if (recognition && listening) {
        try { recognition.stop(); } catch (e) {}
      }
      if ("speechSynthesis" in window) {
        try { window.speechSynthesis.cancel(); } catch (e) {}
      }
      listening = false;
      setVisualState("idle", "");
    }

    function startListening() {
      var lang = shortLang();
      if (!SpeechRecognition) {
        setVisualState("idle", lang === "ta"
          ? "இந்த உலாவியில் மைக் ஆதரவு இல்லை. கீழே தட்டச்சு செய்யவும்."
          : "Mic not supported here. Type your question below.");
        return;
      }
      if (listening && recognition) {
        try { recognition.stop(); } catch (e) {}
        return;
      }
      try {
        recognition = new SpeechRecognition();
        recognition.lang = recLang;
        recognition.interimResults = true;
        recognition.maxAlternatives = 1;

        recognition.onstart = function () {
          listening = true;
          if (heardEl) heardEl.textContent = "";
          setVisualState("listening", lang === "ta" ? "கேட்கிறேன்..." : "Listening...");
        };

        recognition.onresult = function (event) {
          var transcript = "";
          var isFinal = false;
          for (var i = event.resultIndex; i < event.results.length; i++) {
            transcript += event.results[i][0].transcript;
            if (event.results[i].isFinal) isFinal = true;
          }
          if (heardEl) heardEl.textContent = transcript;
          if (textInput) textInput.value = transcript;
          if (isFinal) {
            listening = false;
            askAssistant(transcript);
          }
        };

        recognition.onerror = function (err) {
          listening = false;
          if (err.error === "not-allowed") {
            setVisualState("idle", lang === "ta" ? "மைக் அனுமதி மறுக்கப்பட்டது." : "Mic permission denied. Type below.");
          } else {
            setVisualState("idle", lang === "ta" ? "குரல் கேட்கவில்லை. மீண்டும் தட்டவும்." : "Didn't catch that. Tap mic or type.");
          }
        };

        recognition.onend = function () {
          listening = false;
          if (waveEl && waveEl.classList.contains("is-listening")) {
            setVisualState("idle", lang === "ta" ? "தயார்" : "Ready");
          }
        };

        recognition.start();
      } catch (e) {
        setVisualState("idle", lang === "ta" ? "மீண்டும் முயற்சிக்கவும்." : "Tap mic or type below.");
      }
    }

    // --- Double-click (or drag) to move floating AI button anywhere & remember position ---
    (function setupDraggableFab() {
      var POS_KEY = "uu_ai_fab_pos";
      var moveMode = false;
      var dragging = false;
      var moved = false;
      var startX = 0, startY = 0, origLeft = 0, origTop = 0;
      var clickTimer = null;
      openBtn.style.touchAction = "none";

      function clamp(val, min, max) {
        return Math.max(min, Math.min(max, val));
      }

      function applyPos(left, top) {
        var maxX = Math.max(8, window.innerWidth - openBtn.offsetWidth - 8);
        var maxY = Math.max(8, window.innerHeight - openBtn.offsetHeight - 8);
        var x = clamp(left, 8, maxX);
        var y = clamp(top, 8, maxY);
        openBtn.style.right = "auto";
        openBtn.style.bottom = "auto";
        openBtn.style.left = x + "px";
        openBtn.style.top = y + "px";
        return { x: x, y: y };
      }

      try {
        var saved = JSON.parse(localStorage.getItem(POS_KEY) || "null");
        if (saved && typeof saved.x === "number" && typeof saved.y === "number") {
          applyPos(saved.x, saved.y);
        }
      } catch (e) {}

      function savePos() {
        var rect = openBtn.getBoundingClientRect();
        try {
          localStorage.setItem(POS_KEY, JSON.stringify({ x: rect.left, y: rect.top }));
        } catch (e) {}
      }

      function exitMoveMode() {
        moveMode = false;
        dragging = false;
        openBtn.style.cursor = "pointer";
        openBtn.style.outline = "";
        savePos();
      }

      // Double click toggles sticky move mode: move anywhere, click once to drop!
      openBtn.addEventListener("dblclick", function (ev) {
        ev.preventDefault();
        ev.stopPropagation();
        if (clickTimer) { clearTimeout(clickTimer); clickTimer = null; }
        closeModal();
        if (moveMode) {
          exitMoveMode();
        } else {
          moveMode = true;
          moved = true;
          openBtn.style.cursor = "grabbing";
          openBtn.style.outline = "2px dashed #f59e0b";
        }
      });

      document.addEventListener("mousemove", function (ev) {
        if (moveMode) {
          applyPos(ev.clientX - openBtn.offsetWidth / 2, ev.clientY - openBtn.offsetHeight / 2);
          return;
        }
        if (dragging) {
          var dx = ev.clientX - startX;
          var dy = ev.clientY - startY;
          if (Math.abs(dx) > 6 || Math.abs(dy) > 6) moved = true;
          if (moved) applyPos(origLeft + dx, origTop + dy);
        }
      });

      openBtn.addEventListener("pointerdown", function (ev) {
        if (moveMode) return;
        var rect = openBtn.getBoundingClientRect();
        dragging = true;
        moved = false;
        startX = ev.clientX;
        startY = ev.clientY;
        origLeft = rect.left;
        origTop = rect.top;
      });

      document.addEventListener("pointermove", function (ev) {
        if (!dragging || moveMode) return;
        var dx = ev.clientX - startX;
        var dy = ev.clientY - startY;
        if (Math.abs(dx) > 6 || Math.abs(dy) > 6) moved = true;
        if (moved) applyPos(origLeft + dx, origTop + dy);
      });

      document.addEventListener("pointerup", function () {
        if (dragging) {
          dragging = false;
          if (moved) savePos();
        }
      });

      window.addEventListener("resize", function () {
        if (openBtn.style.left && openBtn.style.top) {
          var r = openBtn.getBoundingClientRect();
          applyPos(r.left, r.top);
        }
      });

      // Suppress modal open when dropping from moveMode or dragging
      openBtn.addEventListener("click", function (ev) {
        if (moveMode) {
          ev.preventDefault();
          ev.stopPropagation();
          exitMoveMode();
          return;
        }
        if (moved) {
          ev.preventDefault();
          ev.stopPropagation();
          moved = false;
          return;
        }
        if (clickTimer) clearTimeout(clickTimer);
        clickTimer = setTimeout(function () {
          clickTimer = null;
          openModal();
        }, 220);
      });
    })();
    closeBtn.addEventListener("click", closeModal);
    startBtn.addEventListener("click", startListening);
    modal.addEventListener("click", function (ev) { if (ev.target === modal) closeModal(); });

    if (clearBtn) {
      clearBtn.addEventListener("click", function () {
        threadEl.innerHTML = welcomeHtml;
        bindQuickChips();
        if ("speechSynthesis" in window) try { window.speechSynthesis.cancel(); } catch (e) {}
        setVisualState("idle", shortLang() === "ta" ? "அரட்டை அழிக்கப்பட்டது" : "Chat cleared");
      });
    }

    if (ttsBtn) {
      ttsBtn.addEventListener("click", function () {
        ttsOn = !ttsOn;
        ttsBtn.textContent = ttsOn ? "🔊" : "🔇";
        if (!ttsOn && "speechSynthesis" in window) window.speechSynthesis.cancel();
      });
    }

    if (textForm) {
      textForm.addEventListener("submit", function (ev) {
        ev.preventDefault();
        if (textInput && textInput.value.trim()) askAssistant(textInput.value.trim());
      });
    }

    for (var i = 0; i < langBtns.length; i++) {
      langBtns[i].addEventListener("click", function () {
        recLang = this.getAttribute("data-voice-lang");
        syncLangBtns();
        applyConsoleLang();
        setVisualState("idle", AI_UI_TEXT[shortLang()].ready);
      });
    }

    for (var j = 0; j < quickChips.length; j++) {
      quickChips[j].addEventListener("click", function () {
        askAssistant(this.getAttribute("data-voice-cmd"));
      });
    }
  });
})();
