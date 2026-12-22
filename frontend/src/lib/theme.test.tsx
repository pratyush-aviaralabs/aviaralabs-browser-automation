import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ThemeProvider, useTheme } from './theme';

// Consumer component to test the hook
function ThemeConsumer() {
  const { theme, toggleTheme } = useTheme();
  return (
    <div>
      <p>Current theme: {theme}</p>
      <button onClick={toggleTheme}>Toggle Theme</button>
    </div>
  );
}

describe('ThemeProvider and useTheme', () => {
  beforeEach(() => {
    // Clear localStorage before each test
    localStorage.clear();
    // Reset data-theme attribute
    document.documentElement.removeAttribute('data-theme');
  });

  afterEach(() => {
    // Clean up after each test
    localStorage.clear();
    document.documentElement.removeAttribute('data-theme');
  });

  it('defaults to light and sets data-theme on <html>', () => {
    render(
      <ThemeProvider>
        <ThemeConsumer />
      </ThemeProvider>
    );

    // Check that data-theme is set to 'light'
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');
    // Check that the hook returns 'light' theme
    expect(screen.getByText('Current theme: light')).toBeInTheDocument();
  });

  it('toggleTheme flips to dark, persists to localStorage, and back', async () => {
    const user = userEvent.setup();
    render(
      <ThemeProvider>
        <ThemeConsumer />
      </ThemeProvider>
    );

    // Initial state should be light
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');
    expect(localStorage.getItem('theme')).toBeNull();

    // Click toggle to switch to dark
    await user.click(screen.getByRole('button', { name: /toggle theme/i }));
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
    expect(localStorage.getItem('theme')).toBe('dark');
    expect(screen.getByText('Current theme: dark')).toBeInTheDocument();

    // Click toggle again to switch back to light
    await user.click(screen.getByRole('button', { name: /toggle theme/i }));
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');
    expect(localStorage.getItem('theme')).toBe('light');
    expect(screen.getByText('Current theme: light')).toBeInTheDocument();
  });

  it('reads an existing "dark" value from localStorage on mount', () => {
    // Pre-populate localStorage with dark theme
    localStorage.setItem('theme', 'dark');

    render(
      <ThemeProvider>
        <ThemeConsumer />
      </ThemeProvider>
    );

    // Should read from localStorage and apply dark theme
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
    expect(screen.getByText('Current theme: dark')).toBeInTheDocument();
  });

  it('reveals a .sc-reveal element once it intersects the viewport', () => {
    // jsdom has no real layout/intersection engine, so IntersectionObserver
    // is mocked to fire its callback as intersecting as soon as it starts
    // observing — this still proves ThemeProvider wires up an observer
    // that adds .sc-reveal-visible, the one thing that actually makes a
    // .sc-reveal element (opacity:0 by default, per theme.css) visible.
    let capturedCallback: IntersectionObserverCallback | null = null;
    const unobserve = vi.fn();
    const disconnect = vi.fn();
    class MockIntersectionObserver {
      constructor(callback: IntersectionObserverCallback) {
        capturedCallback = callback;
      }
      observe(target: Element) {
        capturedCallback?.(
          [{ target, isIntersecting: true } as IntersectionObserverEntry],
          this as unknown as IntersectionObserver,
        );
      }
      unobserve = unobserve;
      disconnect = disconnect;
    }
    vi.stubGlobal('IntersectionObserver', MockIntersectionObserver);

    render(
      <ThemeProvider>
        <div className="sc-reveal" data-testid="reveal-target" />
      </ThemeProvider>
    );

    expect(screen.getByTestId('reveal-target')).toHaveClass('sc-reveal-visible');
    expect(unobserve).toHaveBeenCalled();

    vi.unstubAllGlobals();
  });
});
