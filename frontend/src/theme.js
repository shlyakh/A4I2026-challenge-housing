const button = document.querySelector("#theme-toggle");
const systemTheme = window.matchMedia("(prefers-color-scheme: dark)");
const storageKey = "housing-navigator-theme";

/** @type {"light" | "dark" | null} */
let preference = null;

try {
  const saved = localStorage.getItem(storageKey);
  if (saved === "light" || saved === "dark") preference = saved;
} catch {
  // Use the system theme when storage is unavailable.
}

function applyTheme() {
  const theme = preference ?? (systemTheme.matches ? "dark" : "light");
  document.documentElement.dataset.theme = theme;
  button?.setAttribute("aria-pressed", String(theme === "dark"));
}

button?.addEventListener("click", () => {
  preference = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  try {
    localStorage.setItem(storageKey, preference);
  } catch {
    // Keep the selected theme for the current page.
  }
  applyTheme();
});

systemTheme.addEventListener("change", applyTheme);
applyTheme();
