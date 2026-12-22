import {
  createContext,
  useContext,
  useState,
  useCallback,
  type ReactNode,
  type FC,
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

// Module-level run-once guard. Capture must happen before any component
// renders (a route guard nested under AuthProvider must never see a stale
// isAuthenticated and redirect to /login.html before the token is
// captured), but React's render-purity contract forbids relying on a side
// effect inside a useState lazy initializer: Strict Mode double-invokes it,
// and it would silently re-run if AuthProvider ever remounted or were used
// twice in the tree. Running it once at module evaluation time — before
// React even starts rendering — avoids all of that. captureOAuthToken()
// itself is idempotent, but the guard makes that no longer something this
// code depends on.
let hasCapturedOAuthToken = false;

function runOAuthCaptureOnce(): void {
  if (hasCapturedOAuthToken) {
    return;
  }
  hasCapturedOAuthToken = true;
  captureOAuthToken();
}

runOAuthCaptureOnce();

export const AuthProvider: FC<{ children: ReactNode }> = ({ children }) => {
  const [isAuthenticated, setIsAuthenticated] = useState<boolean>(hasToken);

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
