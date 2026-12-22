import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { authFetch } from './api';

describe('authFetch', () => {
  const originalLocation = window.location;

  beforeEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });

  afterEach(() => {
    localStorage.clear();
    Object.defineProperty(window, 'location', {
      configurable: true,
      writable: true,
      value: originalLocation,
    });
  });

  function mockLocation() {
    Object.defineProperty(window, 'location', {
      configurable: true,
      writable: true,
      value: { ...originalLocation, href: originalLocation.href },
    });
  }

  it('adds Authorization header when a token is stored', async () => {
    localStorage.setItem('auth_token', 'abc');
    const fetchSpy = vi
      .spyOn(global, 'fetch')
      .mockResolvedValue(new Response(null, { status: 200 }));

    await authFetch('/x');

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [, init] = fetchSpy.mock.calls[0];
    const headers = new Headers(init?.headers);
    expect(headers.get('Authorization')).toBe('Bearer abc');
  });

  it('omits Authorization header when no token is stored', async () => {
    const fetchSpy = vi
      .spyOn(global, 'fetch')
      .mockResolvedValue(new Response(null, { status: 200 }));

    await authFetch('/x');

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [, init] = fetchSpy.mock.calls[0];
    const headers = new Headers(init?.headers);
    expect(headers.has('Authorization')).toBe(false);
  });

  it('on a 401 response, clears the token and navigates to /login.html', async () => {
    mockLocation();
    localStorage.setItem('auth_token', 'abc');
    vi.spyOn(global, 'fetch').mockResolvedValue(
      new Response(null, { status: 401 }),
    );

    await authFetch('/x');

    expect(localStorage.getItem('auth_token')).toBeNull();
    expect(window.location.href).toBe('/login.html');
  });

  it('on a non-401 response, leaves the token and location alone', async () => {
    mockLocation();
    localStorage.setItem('auth_token', 'abc');
    const initialHref = window.location.href;
    vi.spyOn(global, 'fetch').mockResolvedValue(
      new Response(null, { status: 200 }),
    );

    await authFetch('/x');

    expect(localStorage.getItem('auth_token')).toBe('abc');
    expect(window.location.href).toBe(initialHref);
  });
});
