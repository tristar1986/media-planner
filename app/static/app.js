(function () {
  // --- Theme toggle (system -> dark -> light) ---
  const THEME_KEY = "theme";
  const mq = window.matchMedia("(prefers-color-scheme: dark)");

  function storedTheme() {
    try {
      const value = localStorage.getItem(THEME_KEY);
      return value === "dark" || value === "light" ? value : "system";
    } catch (error) {
      return "system";
    }
  }

  function applyTheme(mode) {
    if (mode === "dark" || mode === "light") {
      document.documentElement.dataset.theme = mode;
    } else {
      delete document.documentElement.dataset.theme;
    }
    const isDark = mode === "dark" || (mode === "system" && mq.matches);
    const btn = document.querySelector("[data-theme-toggle]");
    if (btn) {
      btn.setAttribute("aria-pressed", String(isDark));
      btn.dataset.mode = mode;
      btn.title = "Theme: " + mode + " (click to switch)";
    }
  }

  applyTheme(storedTheme());
  mq.addEventListener("change", () => {
    if (storedTheme() === "system") applyTheme("system");
  });

  document.addEventListener("click", (event) => {
    const btn = event.target.closest("[data-theme-toggle]");
    if (btn) {
      const current = storedTheme();
      const next = current === "system" ? "dark" : current === "dark" ? "light" : "system";
      try {
        if (next === "system") localStorage.removeItem(THEME_KEY);
        else localStorage.setItem(THEME_KEY, next);
      } catch (error) {
        // Storage unavailable.
      }
      applyTheme(next);
      return;
    }

    // Close open nav menus when clicking outside.
    document.querySelectorAll("details.nav-menu[open]").forEach((menu) => {
      if (!menu.contains(event.target)) {
        menu.removeAttribute("open");
      }
    });
  });

  // --- Confirm dialogs ---
  document.addEventListener("submit", (event) => {
    const form = event.target;
    const msg = form.dataset ? form.dataset.confirm : "";
    if (msg && !window.confirm(msg)) {
      event.preventDefault();
    }
  });

  // --- Auto-submit selects/checkboxes ---
  document.addEventListener("change", (event) => {
    const el = event.target;
    if (el && el.hasAttribute("data-auto-submit") && el.form) {
      if (window.htmx && el.form.hasAttribute("hx-get")) {
        el.form.requestSubmit();
      } else {
        el.form.submit();
      }
    }
  });

  // --- Clear viewer filter chips ---
  document.addEventListener("click", (event) => {
    const clearBtn = event.target.closest("[data-clear-present]");
    if (!clearBtn) return;
    const form = clearBtn.closest("form");
    if (!form) return;
    form.querySelectorAll('input[name="present"]:checked').forEach((cb) => {
      cb.checked = false;
    });
    if (form.requestSubmit) form.requestSubmit();
    else form.submit();
  });
})();
