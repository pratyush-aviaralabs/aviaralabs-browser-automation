import { useId, useState, type FormEvent } from 'react';
import { Moon, Sun } from 'lucide-react';
import { useTheme, RELAY_LOGO_LIGHT, RELAY_LOGO_DARK } from '../lib/theme';
import Button from '../components/ui/Button';
import Input from '../components/ui/Input';
import Label from '../components/ui/Label';
import Card from '../components/ui/Card';

// Ported from backend/dealercenter_agent/web/static/login.html (markup lines
// 13-54, script lines 58-93): same two fetch calls, same field names, same
// error copy. `/app-relay` is Live Run — a different, untouched app outside
// this SPA — so a successful login does a real browser navigation via
// window.location.href rather than a React Router <Navigate>.
export default function LoginPage() {
  const { theme, toggleTheme } = useTheme();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const emailId = useId();
  const passwordId = useId();

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);

    const body = new URLSearchParams({ username: email, password });

    const response = await fetch('/auth/jwt/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body,
    });

    if (!response.ok) {
      setError('Incorrect email or password.');
      return;
    }

    const data = await response.json();
    localStorage.setItem('auth_token', data.access_token);
    window.location.href = '/app-relay';
  };

  const handleGoogleSignIn = async () => {
    const response = await fetch('/auth/google/authorize');
    const data = await response.json();
    window.location.href = data.authorization_url;
  };

  return (
    <div className="h-full flex items-center justify-center">
      <button
        className="sc-icon-btn"
        aria-label="Toggle theme"
        style={{ position: 'fixed', top: '1rem', right: '1rem' }}
        onClick={toggleTheme}
      >
        {theme === 'dark' ? <Sun /> : <Moon />}
      </button>

      <Card className="p-6 w-full max-w-sm flex flex-col gap-4 sc-reveal">
        <img
          src={theme === 'dark' ? RELAY_LOGO_DARK : RELAY_LOGO_LIGHT}
          alt="Aviara Relay"
          className="sc-sidebar-logo"
          style={{ height: '1.75rem', alignSelf: 'center', marginBottom: '0.25rem' }}
        />
        <div className="text-center">
          <div className="sc-page-title">Sign in</div>
          <div className="sc-page-subtitle">Aviara Relay</div>
        </div>

        <form className="flex flex-col gap-3" onSubmit={handleSubmit}>
          <div>
            <Label htmlFor={emailId}>Email</Label>
            <Input
              id={emailId}
              name="email"
              type="email"
              required
              className="w-full"
              autoComplete="username"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
            />
          </div>
          <div>
            <Label htmlFor={passwordId}>Password</Label>
            <Input
              id={passwordId}
              name="password"
              type="password"
              required
              className="w-full"
              autoComplete="current-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
            />
          </div>
          {error && (
            <div className="text-sm" style={{ color: 'hsl(var(--destructive))' }}>
              {error}
            </div>
          )}
          <Button type="submit" className="w-full">
            Sign in
          </Button>
        </form>

        <div
          className="flex items-center gap-2 text-sm"
          style={{ color: 'hsl(var(--muted-foreground))' }}
        >
          <div className="flex-1 h-px" style={{ background: 'hsl(var(--border))' }} />
          or
          <div className="flex-1 h-px" style={{ background: 'hsl(var(--border))' }} />
        </div>

        <Button type="button" variant="outline" className="w-full" onClick={handleGoogleSignIn}>
          <svg width="16" height="16" viewBox="0 0 48 48" aria-hidden="true">
            <path
              fill="#FFC107"
              d="M43.611 20.083H42V20H24v8h11.303c-1.649 4.657-6.08 8-11.303 8-6.627 0-12-5.373-12-12s5.373-12 12-12c3.059 0 5.842 1.154 7.961 3.039l5.657-5.657C34.046 6.053 29.268 4 24 4 12.955 4 4 12.955 4 24s8.955 20 20 20 20-8.955 20-20c0-1.341-.138-2.65-.389-3.917z"
            />
            <path
              fill="#FF3D00"
              d="M6.306 14.691l6.571 4.819C14.655 15.108 18.961 12 24 12c3.059 0 5.842 1.154 7.961 3.039l5.657-5.657C34.046 6.053 29.268 4 24 4 16.318 4 9.656 8.337 6.306 14.691z"
            />
            <path
              fill="#4CAF50"
              d="M24 44c5.166 0 9.86-1.977 13.409-5.192l-6.19-5.238C29.211 35.091 26.715 36 24 36c-5.202 0-9.619-3.317-11.283-7.946l-6.522 5.025C9.505 39.556 16.227 44 24 44z"
            />
            <path
              fill="#1976D2"
              d="M43.611 20.083H42V20H24v8h11.303a12.04 12.04 0 0 1-4.087 5.571l.003-.002 6.19 5.238C36.971 39.205 44 34 44 24c0-1.341-.138-2.65-.389-3.917z"
            />
          </svg>
          Sign in with Google
        </Button>
      </Card>
    </div>
  );
}
