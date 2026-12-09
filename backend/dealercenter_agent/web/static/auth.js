// Shared JWT wiring for every dashboard page (index.html, invoices.html,
// workflow_runs.html, schedulers.html). Loaded as a plain <script> tag —
// not a module — so authFetch/logout are callable as-is by each page's
// existing inline scripts.

// Google login lands the browser on /auth/google/callback, which the
// backend's OAuthCallbackRedirectMiddleware turns into a redirect back
// here with the token as a query param (it can't be delivered any other
// way — there's no cookie, the token only ever lives in localStorage).
// Runs immediately, before requireAuth() in the page's next <script>
// tag, so a page landed on straight from Google doesn't get bounced to
// /login.html for "having no token yet".
(function captureOAuthToken() {
  const params = new URLSearchParams(window.location.search);
  const token = params.get("token");
  if (!token) {
    return;
  }
  localStorage.setItem("auth_token", token);
  params.delete("token");
  const query = params.toString();
  const cleanUrl = window.location.pathname + (query ? "?" + query : "") + window.location.hash;
  window.history.replaceState({}, "", cleanUrl);
})();

function authFetch(url, options) {
  options = options || {};
  const token = localStorage.getItem("auth_token");
  const headers = new Headers(options.headers || {});
  if (token) {
    headers.set("Authorization", "Bearer " + token);
  }
  return fetch(url, { ...options, headers }).then((response) => {
    if (response.status === 401) {
      localStorage.removeItem("auth_token");
      window.location.href = "/login.html";
    }
    return response;
  });
}

function logout() {
  localStorage.removeItem("auth_token");
  window.location.href = "/login.html";
}

// Page shells (/app-relay, /invoices.html, etc.) are served without any
// server-side auth check — the JWT lives in localStorage, invisible to
// a plain GET navigation, so the server can't gate the page itself.
// Call this at the top of every dashboard page instead: it redirects
// immediately if no token is even present. A present-but-expired/
// invalid token is still caught by authFetch's own 401 handling on
// that page's first real API call — this only closes the gap for a
// page (like Live Run) that doesn't necessarily make one on load.
function requireAuth() {
  if (!localStorage.getItem("auth_token")) {
    window.location.href = "/login.html";
  }
}
