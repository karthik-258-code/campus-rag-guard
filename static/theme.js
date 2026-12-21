// Runs in <head> before the page paints, so there is no white flash in dark mode.
// Dark by default; the toggle's choice is remembered in this browser.
(function () {
  let theme = "dark";
  try {
    theme = localStorage.getItem("theme") || "dark";
  } catch (_) { /* storage blocked: stay dark */ }
  document.documentElement.classList.toggle("dark", theme === "dark");
})();
