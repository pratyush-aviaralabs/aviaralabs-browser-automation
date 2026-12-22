import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { useAuth as UseAuthType } from './auth';

function makeAuthConsumer(useAuth: typeof UseAuthType) {
  return function AuthConsumer() {
    const { isAuthenticated, logout } = useAuth();
    return (
      <div>
        <p>Authenticated: {String(isAuthenticated)}</p>
        <button onClick={logout}>Logout</button>
      </div>
    );
  };
}

describe('AuthProvider and useAuth', () => {
  const originalLocation = window.location;

  beforeEach(() => {
    localStorage.clear();
    window.history.pushState({}, '', '/');
    // The capture-once guard lives at module scope, so each test needs a
    // fresh module instance to simulate "a fresh page load" rather than
    // reusing whatever instance a previous test already captured with.
    vi.resetModules();
  });

  afterEach(() => {
    localStorage.clear();
    window.history.pushState({}, '', '/');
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

  it('captures a ?token= query param into localStorage and strips it from the URL before any component renders', async () => {
    window.history.pushState({}, '', '/app-relay?token=xyz&foo=bar');

    // Importing the module is the "page load" moment: the capture must
    // already have happened by the time this resolves, with no component
    // ever having rendered.
    const { AuthProvider, useAuth } = await import('./auth');

    expect(localStorage.getItem('auth_token')).toBe('xyz');
    expect(window.location.search).toBe('?foo=bar');

    // Rendering afterwards should simply reflect the already-captured state.
    const AuthConsumer = makeAuthConsumer(useAuth);
    render(
      <AuthProvider>
        <AuthConsumer />
      </AuthProvider>,
    );
    expect(screen.getByText('Authenticated: true')).toBeInTheDocument();
  });

  it('useAuth().isAuthenticated reflects whether auth_token is present', async () => {
    const { AuthProvider: AuthProvider1, useAuth: useAuth1 } = await import(
      './auth'
    );
    const AuthConsumer1 = makeAuthConsumer(useAuth1);
    const { unmount } = render(
      <AuthProvider1>
        <AuthConsumer1 />
      </AuthProvider1>,
    );
    expect(screen.getByText('Authenticated: false')).toBeInTheDocument();
    unmount();

    localStorage.setItem('auth_token', 'abc');
    vi.resetModules();
    const { AuthProvider: AuthProvider2, useAuth: useAuth2 } = await import(
      './auth'
    );
    const AuthConsumer2 = makeAuthConsumer(useAuth2);
    render(
      <AuthProvider2>
        <AuthConsumer2 />
      </AuthProvider2>,
    );
    expect(screen.getByText('Authenticated: true')).toBeInTheDocument();
  });

  it('logout() clears the token and navigates to /login.html', async () => {
    mockLocation();
    const user = userEvent.setup();
    localStorage.setItem('auth_token', 'abc');

    const { AuthProvider, useAuth } = await import('./auth');
    const AuthConsumer = makeAuthConsumer(useAuth);

    render(
      <AuthProvider>
        <AuthConsumer />
      </AuthProvider>,
    );

    await user.click(screen.getByRole('button', { name: /logout/i }));

    expect(localStorage.getItem('auth_token')).toBeNull();
    expect(window.location.href).toBe('/login.html');
  });
});
