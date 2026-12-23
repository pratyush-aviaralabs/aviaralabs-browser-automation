import { render, screen } from '@testing-library/react';
import App from './App';

test('renders without crashing', () => {
  render(<App />);
  expect(document.body).toBeTruthy();
});

// Server serves the same bundle for a page's clean path and its .html
// alias, but only the clean path is a real Route — these confirm the
// .html aliases don't just 200 with nothing rendered (the bug a bare
// `/login.html` hit in production: no matching Route, blank page).
describe('.html alias routes', () => {
  test('/login.html renders the login page, not a blank screen', () => {
    window.history.pushState({}, '', '/login.html');
    render(<App />);
    expect(screen.getAllByText('Sign in').length).toBeGreaterThan(0);
    expect(window.location.pathname).toBe('/login');
  });

  test('/app-relay/invoices.html redirects to the clean path (then to /login, unauthenticated)', () => {
    window.history.pushState({}, '', '/app-relay/invoices.html');
    render(<App />);
    expect(window.location.pathname).toBe('/login');
  });
});
