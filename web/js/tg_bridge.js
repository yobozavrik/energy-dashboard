/* Telegram Mini App Bridge for Home Energy Dashboard */
(function () {
  const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
  const initData = tg && tg.initData ? String(tg.initData) : "";
  const isMiniApp = Boolean(tg && initData.length > 0);

  // Patch global fetch so all /api/* requests carry X-Telegram-Init-Data when inside Telegram
  if (isMiniApp && typeof window.fetch === "function") {
    const origFetch = window.fetch.bind(window);
    window.fetch = function (input, init) {
      const url = typeof input === "string" ? input : (input && input.url) || "";
      if (url.startsWith("/api/")) {
        const opts = Object.assign({}, init || {});
        const headers = new Headers(opts.headers || {});
        headers.set("X-Telegram-Init-Data", initData);
        opts.headers = headers;
        opts.credentials = "same-origin";
        return origFetch(input, opts);
      }
      return origFetch(input, init);
    };
  }

  function showAuthGate(message) {
    if (document.getElementById("tg-auth-gate")) return;
    const gate = document.createElement("div");
    gate.id = "tg-auth-gate";
    gate.className = "tg-auth-gate";
    gate.innerHTML = `
      <div class="tg-auth-card">
        <div class="tg-auth-icon">⚡</div>
        <h2>Home Energy Dashboard</h2>
        <p>${message || "Доступ до домашньої енергетики відкрито лише з авторизованого Telegram-бота."}</p>
        <div class="tg-auth-hint">Відкрийте застосунок через кнопку <strong>«⚡ Панель»</strong> у вашому Telegram-боті.</div>
      </div>
    `;
    document.body.appendChild(gate);
  }

  function syncChrome(theme) {
    if (!isMiniApp) return;
    const bg = theme === "light" ? "#f4f5f7" : "#0b0d12";
    try {
      tg.setHeaderColor(bg);
      tg.setBackgroundColor(bg);
    } catch {}
  }

  function haptic(kind) {
    if (!isMiniApp || !tg.HapticFeedback) return;
    try {
      if (kind === "success" || kind === "warning" || kind === "error") {
        tg.HapticFeedback.notificationOccurred(kind);
      } else {
        tg.HapticFeedback.impactOccurred(kind || "light");
      }
    } catch {}
  }

  function confirmAction(text, onConfirm) {
    if (isMiniApp && typeof tg.showConfirm === "function") {
      tg.showConfirm(text, (ok) => {
        if (ok) onConfirm();
      });
    } else if (window.confirm(text)) {
      onConfirm();
    }
  }

  let backHandlerBound = false;
  function onRouteChange(route) {
    if (!isMiniApp || !tg.BackButton) return;
    if (!backHandlerBound) {
      tg.BackButton.onClick(() => {
        haptic("light");
        if (typeof window.navigate === "function") window.navigate("overview", true);
        else location.hash = "#overview";
      });
      backHandlerBound = true;
    }
    if (route && route !== "overview") {
      tg.BackButton.show();
    } else {
      tg.BackButton.hide();
    }
  }

  async function boot() {
    if (isMiniApp) {
      document.documentElement.classList.add("tg-webapp");
      try {
        tg.ready();
        tg.expand();
        if (typeof tg.disableVerticalSwipes === "function") tg.disableVerticalSwipes();
      } catch {}

      if (tg.colorScheme === "light" || tg.colorScheme === "dark") {
        document.documentElement.setAttribute("data-theme", tg.colorScheme);
        syncChrome(tg.colorScheme);
      }

      try {
        const resp = await fetch("/api/auth/telegram", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ initData }),
        });
        const data = await resp.json();
        if (!resp.ok || !data.ok) {
          showAuthGate(data.error || "Не вдалося авторизуватися через Telegram");
          return false;
        }
      } catch (e) {
        showAuthGate("Помилка підключення до домашнього сервера.");
        return false;
      }
      return true;
    }

    // Outside Telegram: check if local bypass is allowed or external auth is required
    try {
      const probe = await fetch("/api/live");
      if (probe.status === 401) {
        const data = await probe.json().catch(() => ({}));
        showAuthGate(data.error || "Доступ дозволено лише через Telegram Mini App.");
        return false;
      }
    } catch {}
    return true;
  }

  window.TGBridge = {
    isMiniApp,
    initData,
    boot,
    syncChrome,
    haptic,
    confirm: confirmAction,
    onRouteChange,
  };
})();
