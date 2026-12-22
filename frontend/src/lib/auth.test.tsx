import { describe, it, expect, beforeEach, afterEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AuthProvider, useAuth } from './auth';

function AuthConsumer() {
  const { isAuthenticated, logout } = useAuth();
  return (
    <div>
      <p>Authenticated: {String(isAuthenticated)}</p>
      <button onClick={logout}>Logout</button>
    </div>
  );
}

describe('AuthProvider and useAuth', () => {
  const originalLocation = window.location;

  beforeEach(() => {
    localStorage.clear();
    window.history.pushState({}, '', '/');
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

  it('on mount, captures a ?token= query param into localStorage and strips it from the URL', () => {
    window.history.pushState({}, '', '/app-relay?token=xyz&foo=bar');

    render(
      <AuthProvider>
        <AuthConsumer />
      </AuthProvider>,
    );

    expect(localStorage.getItem('auth_token')).toBe('xyz');
    expect(window.location.search).toBe('?foo=bar');
  });

  it('useAuth().isAuthenticated reflects whether auth_token is present', () => {
    const { unmount } = render(
      <AuthProvider>
        <AuthConsumer />
      </AuthProvider>,
    );
    expect(screen.getByText('Authenticated: false')).toBeInTheDocument();
    unmount();

    localStorage.setItem('auth_token', 'abc');
    render(
      <AuthProvider>
        <AuthConsumer />
      </AuthProvider>,
    );
    expect(screen.getByText('Authenticated: true')).toBeInTheDocument();
  });

  it('logout() clears the token and navigates to /login.html', async () => {
    mockLocation();
    const user = userEvent.setup();
    localStorage.setItem('auth_token', 'abc');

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
