import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ThemeProvider, RELAY_LOGO_LIGHT, RELAY_LOGO_DARK } from '../lib/theme';
import LoginPage from './LoginPage';

function renderLoginPage() {
  return render(
    <ThemeProvider>
      <LoginPage />
    </ThemeProvider>,
  );
}

describe('LoginPage', () => {
  const originalLocation = window.location;

  beforeEach(() => {
    localStorage.clear();
    Object.defineProperty(window, 'location', {
      configurable: true,
      writable: true,
      value: { ...originalLocation, href: originalLocation.href },
    });
  });

  afterEach(() => {
    localStorage.clear();
    Object.defineProperty(window, 'location', {
      configurable: true,
      writable: true,
      value: originalLocation,
    });
    vi.restoreAllMocks();
  });

  it('renders the Aviara Relay logo using the light-theme asset by default', () => {
    renderLoginPage();

    const logo = screen.getByAltText('Aviara Relay') as HTMLImageElement;
    expect(logo.src).toContain(RELAY_LOGO_LIGHT);
  });

  it('swaps the logo to the dark-theme asset when the theme is dark', async () => {
    localStorage.setItem('theme', 'dark');

    renderLoginPage();

    const logo = (await screen.findByAltText('Aviara Relay')) as HTMLImageElement;
    expect(logo.src).toContain(RELAY_LOGO_DARK);
  });

  it('submitting valid credentials stores the token and navigates to /app-relay', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: () => Promise.resolve({ access_token: 'tok' }),
    });
    vi.stubGlobal('fetch', fetchMock);

    renderLoginPage();

    await user.type(screen.getByLabelText(/email/i), 'user@example.com');
    await user.type(screen.getByLabelText(/password/i), 'secret123');
    await user.click(screen.getByRole('button', { name: 'Sign in' }));

    await waitFor(() => {
      expect(localStorage.getItem('auth_token')).toBe('tok');
    });
    expect(window.location.href).toBe('/app-relay');

    expect(fetchMock).toHaveBeenCalledWith(
      '/auth/jwt/login',
      expect.objectContaining({
        method: 'POST',
        headers: expect.objectContaining({
          'Content-Type': 'application/x-www-form-urlencoded',
        }),
      }),
    );
    const callBody = fetchMock.mock.calls[0][1].body as URLSearchParams;
    expect(callBody.get('username')).toBe('user@example.com');
    expect(callBody.get('password')).toBe('secret123');
  });

  it('a non-ok login response shows "Incorrect email or password." and does not navigate', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn().mockResolvedValue({ ok: false });
    vi.stubGlobal('fetch', fetchMock);

    renderLoginPage();

    await user.type(screen.getByLabelText(/email/i), 'user@example.com');
    await user.type(screen.getByLabelText(/password/i), 'wrongpass');
    await user.click(screen.getByRole('button', { name: 'Sign in' }));

    await waitFor(() => {
      expect(screen.getByText('Incorrect email or password.')).toBeInTheDocument();
    });

    expect(window.location.href).toBe(originalLocation.href);
    expect(localStorage.getItem('auth_token')).toBeNull();
  });

  it('clicking "Sign in with Google" navigates to the authorization_url the backend returns', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: () =>
        Promise.resolve({
          authorization_url: 'https://accounts.google.com/o/oauth2/auth?foo=bar',
        }),
    });
    vi.stubGlobal('fetch', fetchMock);

    renderLoginPage();

    await user.click(screen.getByRole('button', { name: /sign in with google/i }));

    await waitFor(() => {
      expect(window.location.href).toBe(
        'https://accounts.google.com/o/oauth2/auth?foo=bar',
      );
    });

    expect(fetchMock).toHaveBeenCalledWith('/auth/google/authorize');
  });
});
