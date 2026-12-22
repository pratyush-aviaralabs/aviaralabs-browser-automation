import {
  createContext,
  useContext,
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
  // Capture runs in the lazy initializer, not a useEffect: effects fire
  // bottom-up (children before parents), so a route guard nested under
  // AuthProvider could see a stale isAuthenticated and redirect to
  // /login.html before AuthProvider's own effect ever ran. Running the
  // capture here guarantees the first isAuthenticated value any consumer
  // ever observes already reflects a captured token — mirrors auth.js's
  // captureOAuthToken running ahead of requireAuth().
  const [isAuthenticated, setIsAuthenticated] = useState<boolean>(() => {
    captureOAuthToken();
    return hasToken();
  });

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
