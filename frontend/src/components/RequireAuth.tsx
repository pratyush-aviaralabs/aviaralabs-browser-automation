import type { ReactNode } from 'react';
import { Navigate } from 'react-router-dom';
import { useAuth } from '../lib/auth';

interface RequireAuthProps {
  children: ReactNode;
}

// Route guard: redirects to /login.html when there's no valid session.
// Task 7's RequireSuperadmin composes with this but is a separate check.
export default function RequireAuth({ children }: RequireAuthProps) {
  const { isAuthenticated } = useAuth();
  if (!isAuthenticated) {
    return <Navigate to="/login.html" replace />;
  }
  return <>{children}</>;
}
