// Authenticated-fetch wrapper, ported from
// backend/dealercenter_agent/web/static/auth.js's authFetch: same header
// logic, same 401 handling, same redirect target.

export function authFetch(
  url: string,
  options: RequestInit = {},
): Promise<Response> {
  const token = localStorage.getItem('auth_token');
  const headers = new Headers(options.headers || {});
  if (token) {
    headers.set('Authorization', `Bearer ${token}`);
  }
  return fetch(url, { ...options, headers }).then((response) => {
    if (response.status === 401) {
      localStorage.removeItem('auth_token');
      window.location.href = '/login.html';
    }
    return response;
  });
}
