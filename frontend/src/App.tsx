import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { AuthProvider } from './lib/auth';
import { ThemeProvider } from './lib/theme';
import Layout from './components/Layout';
import RequireAuth from './components/RequireAuth';
import LoginPage from './pages/LoginPage';
import InvoicesPage from './pages/InvoicesPage';
import WorkflowsPage from './pages/WorkflowsPage';
import WorkflowRunsPage from './pages/WorkflowRunsPage';
import SchedulersPage from './pages/SchedulersPage';
import IntegrationsPage from './pages/IntegrationsPage';
import OrganizationsPage from './pages/OrganizationsPage';
import UserManagementPage from './pages/UserManagementPage';

function App() {
  return (
    <AuthProvider>
      <ThemeProvider>
        <BrowserRouter>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route
              path="/app-relay/invoices"
              element={
                <RequireAuth>
                  <Layout>
                    <InvoicesPage />
                  </Layout>
                </RequireAuth>
              }
            />
            <Route
              path="/app-relay/workflows"
              element={
                <RequireAuth>
                  <Layout>
                    <WorkflowsPage />
                  </Layout>
                </RequireAuth>
              }
            />
            <Route
              path="/app-relay/workflow-runs"
              element={
                <RequireAuth>
                  <Layout>
                    <WorkflowRunsPage />
                  </Layout>
                </RequireAuth>
              }
            />
            <Route
              path="/app-relay/schedulers"
              element={
                <RequireAuth>
                  <Layout>
                    <SchedulersPage />
                  </Layout>
                </RequireAuth>
              }
            />
            <Route
              path="/app-relay/integrations"
              element={
                <RequireAuth>
                  <Layout>
                    <IntegrationsPage />
                  </Layout>
                </RequireAuth>
              }
            />
            <Route
              path="/app-relay/organizations"
              element={
                <RequireAuth>
                  <Layout>
                    <OrganizationsPage />
                  </Layout>
                </RequireAuth>
              }
            />
            <Route
              path="/app-relay/users"
              element={
                <RequireAuth>
                  <Layout>
                    <UserManagementPage />
                  </Layout>
                </RequireAuth>
              }
            />

            {/* .html aliases — the backend serves the same bundle for these
            paths (kept for anything outside this SPA that still hardcodes
            them: Live Run's own auth.js, gmail_integration.py's OAuth
            redirect, and any old bookmark), but this SPA's own routes above
            are all .html-free, so without these a visitor landing on one
            of these paths would get a 200 with nothing rendered — no Route
            matches "/login.html" just because "/login" does. Each one
            silently fixes up the URL to the clean path instead. */}
            <Route path="/login.html" element={<Navigate to="/login" replace />} />
            <Route path="/app-relay/invoices.html" element={<Navigate to="/app-relay/invoices" replace />} />
            <Route path="/app-relay/workflows.html" element={<Navigate to="/app-relay/workflows" replace />} />
            <Route path="/app-relay/workflow-runs.html" element={<Navigate to="/app-relay/workflow-runs" replace />} />
            <Route path="/app-relay/schedulers.html" element={<Navigate to="/app-relay/schedulers" replace />} />
            <Route path="/app-relay/integrations.html" element={<Navigate to="/app-relay/integrations" replace />} />
            <Route path="/app-relay/organizations.html" element={<Navigate to="/app-relay/organizations" replace />} />
          </Routes>
        </BrowserRouter>
      </ThemeProvider>
    </AuthProvider>
  );
}

export default App;
