// Runs before first paint (see base.html) so a saved theme choice doesn't flash the wrong colours.
(function () {
  try {
    var theme = localStorage.getItem("theme");
    if (theme === "dark" || theme === "light") document.documentElement.dataset.theme = theme;
  } catch (error) {
    // Storage blocked (e.g. private browsing): fall back to the system setting.
  }
})();
