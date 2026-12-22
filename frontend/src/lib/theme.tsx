import {
  createContext,
  useContext,
  useEffect,
  useState,
  type ReactNode,
  type FC,
} from 'react';

export const RELAY_LOGO_LIGHT = '/aviara-relay-logo.avif';
export const RELAY_LOGO_DARK = '/aviara-relay-light-logo.avif';

type Theme = 'light' | 'dark';

interface ThemeContextType {
  theme: Theme;
  toggleTheme: () => void;
}

const ThemeContext = createContext<ThemeContextType | undefined>(undefined);

export const ThemeProvider: FC<{ children: ReactNode }> = ({ children }) => {
  const [theme, setTheme] = useState<Theme>('light');

  useEffect(() => {
    // Read from localStorage on mount
    const storedTheme = localStorage.getItem('theme') as Theme | null;
    const initialTheme = storedTheme || 'light';

    setTheme(initialTheme);
    document.documentElement.setAttribute('data-theme', initialTheme);
  }, []);

  useEffect(() => {
    // Ported from theme.js's initRevealAnimations(): .sc-reveal elements
    // start at opacity:0 (theme.css) and only become visible once
    // .sc-reveal-visible is added, which this IntersectionObserver does on
    // first intersection. Every route this app serves is reached via a
    // full browser navigation (login redirects, logout, 401 handling all
    // use window.location.href, never client-side routing to /login.html),
    // so a single mount-time scan — same as the original's one-shot
    // DOMContentLoaded listener — covers every page load.
    const targets = document.querySelectorAll('.sc-reveal');
    if (targets.length === 0) return;

    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            entry.target.classList.add('sc-reveal-visible');
            observer.unobserve(entry.target);
          }
        }
      },
      { threshold: 0.1 },
    );
    targets.forEach((el) => observer.observe(el));

    return () => observer.disconnect();
  }, []);

  const toggleTheme = () => {
    setTheme((prevTheme) => {
      const newTheme: Theme = prevTheme === 'light' ? 'dark' : 'light';
      document.documentElement.setAttribute('data-theme', newTheme);
      localStorage.setItem('theme', newTheme);
      return newTheme;
    });
  };

  return (
    <ThemeContext.Provider value={{ theme, toggleTheme }}>
      {children}
    </ThemeContext.Provider>
  );
};

export const useTheme = (): ThemeContextType => {
  const context = useContext(ThemeContext);
  if (context === undefined) {
    throw new Error('useTheme must be used within a ThemeProvider');
  }
  return context;
};
