// Shared across every app page (and login.html): light/dark theme
// toggle persisted in localStorage (light is the default — nothing
// stored means light), logo swapping between the two Aviara Relay
// logo variants, and the small-screen sidebar overlay. Loaded as a
// plain <script> right after theme.css, not deferred — the IIFE below
// runs before first paint so there's no flash of the wrong theme.
// Every other piece here is a safe no-op on a page that doesn't have
// the matching element (not every page has a sidebar, e.g. login.html).

(function setInitialTheme() {
  const saved = localStorage.getItem("theme");
  document.documentElement.setAttribute("data-theme", saved === "dark" ? "dark" : "light");
})();

const RELAY_LOGO_LIGHT = "/aviara-relay-logo.avif"; // dark-on-light mark, for the light theme
const RELAY_LOGO_DARK = "/aviara-relay-light-logo.avif"; // light-on-dark mark, for the dark theme — same pairing the landing page itself uses

function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem("theme", theme);

  const logoSrc = theme === "dark" ? RELAY_LOGO_DARK : RELAY_LOGO_LIGHT;
  document.querySelectorAll("[data-relay-logo]").forEach((img) => {
    img.src = logoSrc;
  });

  const toggleIcon = document.getElementById("theme-toggle-icon");
  if (toggleIcon) {
    toggleIcon.setAttribute("data-lucide", theme === "dark" ? "sun" : "moon");
    if (window.lucide) window.lucide.createIcons();
  }
}

function initTheme() {
  applyTheme(document.documentElement.getAttribute("data-theme") || "light");
  const toggleBtn = document.getElementById("theme-toggle");
  if (toggleBtn) {
    toggleBtn.addEventListener("click", () => {
      const current = document.documentElement.getAttribute("data-theme");
      applyTheme(current === "dark" ? "light" : "dark");
    });
  }
}

function initSidebar() {
  const sidebar = document.getElementById("sidebar");
  const openBtn = document.getElementById("sidebar-toggle");
  const backdrop = document.getElementById("sidebar-backdrop");
  if (!sidebar || !openBtn) return;

  const close = () => {
    sidebar.classList.remove("open");
    if (backdrop) backdrop.classList.remove("open");
  };
  const open = () => {
    sidebar.classList.add("open");
    if (backdrop) backdrop.classList.add("open");
  };

  openBtn.addEventListener("click", open);
  if (backdrop) backdrop.addEventListener("click", close);
  sidebar.querySelectorAll("a").forEach((a) => a.addEventListener("click", close));
}

// Sparing fade/slide-in for .sc-reveal elements — same IntersectionObserver
// pattern the landing page already uses.
function initRevealAnimations() {
  const targets = document.querySelectorAll(".sc-reveal");
  if (!targets.length) return;
  const observer = new IntersectionObserver(
    (entries) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          entry.target.classList.add("sc-reveal-visible");
          observer.unobserve(entry.target);
        }
      });
    },
    { threshold: 0.1 }
  );
  targets.forEach((el) => observer.observe(el));
}

// Which organization the logged-in user is in, shown under the "Relay"
// wordmark. Needs authFetch (from auth.js, loaded right after this
// script on every app page) — a safe no-op if the page has neither
// authFetch nor the target element (e.g. login.html has neither).
function initOrgContext() {
  const el = document.getElementById("sidebar-org-name");
  if (!el || typeof authFetch !== "function") return;
  authFetch("/users/me")
    .then((resp) => (resp.ok ? resp.json() : null))
    .then((data) => {
      if (data && data.tenant_name) el.textContent = data.tenant_name;
    })
    .catch(() => {}); // context is a nice-to-have, never blocks the page
}

document.addEventListener("DOMContentLoaded", () => {
  initTheme();
  initSidebar();
  initRevealAnimations();
  initOrgContext();
});
