import {
  createContext,
  useContext,
  useEffect,
  useState,
  useCallback,
  ReactNode,
  FC,
} from 'react';

interface AuthContextType {
  isAuthenticated: boolean;
  logout: () => void;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

function hasToken(): boolean {
  return localStorage.getItem('auth_token') !== null;
}

// Mirrors auth.js's captureOAuthToken: Google login lands the browser back
// here with the token as a `?token=` query param (no cookie — the token
// only ever lives in localStorage). Must run before any route-guard logic
// decides whether to redirect to /login.html.
function captureOAuthToken(): void {
  const params = new URLSearchParams(window.location.search);
  const token = params.get('token');
  if (!token) {
    return;
  }
  localStorage.setItem('auth_token', token);
  params.delete('token');
  const query = params.toString();
  const cleanUrl =
    window.location.pathname +
    (query ? '?' + query : '') +
    window.location.hash;
  window.history.replaceState({}, '', cleanUrl);
}

export const AuthProvider: FC<{ children: ReactNode }> = ({ children }) => {
  const [isAuthenticated, setIsAuthenticated] = useState<boolean>(() =>
    hasToken(),
  );

  useEffect(() => {
    captureOAuthToken();
    setIsAuthenticated(hasToken());
    // Runs once on mount, before children render conditionally on auth
    // state — mirrors auth.js's captureOAuthToken running ahead of
    // requireAuth().
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const logout = useCallback(() => {
    localStorage.removeItem('auth_token');
    setIsAuthenticated(false);
    window.location.href = '/login.html';
  }, []);

  return (
    <AuthContext.Provider value={{ isAuthenticated, logout }}>
      {children}
    </AuthContext.Provider>
  );
};

export const useAuth = (): AuthContextType => {
  const context = useContext(AuthContext);
  if (context === undefined) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
};
