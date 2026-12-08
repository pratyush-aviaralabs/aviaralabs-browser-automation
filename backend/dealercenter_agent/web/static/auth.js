// Shared JWT wiring for every dashboard page (index.html, invoices.html,
// workflow_runs.html, schedulers.html). Loaded as a plain <script> tag —
// not a module — so authFetch/logout are callable as-is by each page's
// existing inline scripts.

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
