import { BrowserRouter, Routes, Route } from 'react-router-dom';
import { AuthProvider } from './lib/auth';
import { ThemeProvider } from './lib/theme';
import Layout from './components/Layout';
import RequireAuth from './components/RequireAuth';
import LoginPage from './pages/LoginPage';
import InvoicesPage from './pages/InvoicesPage';
import WorkflowRunsPage from './pages/WorkflowRunsPage';
import SchedulersPage from './pages/SchedulersPage';
import IntegrationsPage from './pages/IntegrationsPage';
import OrganizationsPage from './pages/OrganizationsPage';

function App() {
  return (
    <AuthProvider>
      <ThemeProvider>
        <BrowserRouter>
          <Routes>
            <Route path="/login.html" element={<LoginPage />} />
            <Route
              path="/app-relay/invoices.html"
              element={
                <RequireAuth>
                  <Layout>
                    <InvoicesPage />
                  </Layout>
                </RequireAuth>
              }
            />
            <Route
              path="/app-relay/workflow-runs.html"
              element={
                <RequireAuth>
                  <Layout>
                    <WorkflowRunsPage />
                  </Layout>
                </RequireAuth>
              }
            />
            <Route
              path="/app-relay/schedulers.html"
              element={
                <RequireAuth>
                  <Layout>
                    <SchedulersPage />
                  </Layout>
                </RequireAuth>
              }
            />
            <Route
              path="/app-relay/integrations.html"
              element={
                <RequireAuth>
                  <Layout>
                    <IntegrationsPage />
                  </Layout>
                </RequireAuth>
              }
            />
            <Route
              path="/app-relay/organizations.html"
              element={
                <RequireAuth>
                  <Layout>
                    <OrganizationsPage />
                  </Layout>
                </RequireAuth>
              }
            />
          </Routes>
        </BrowserRouter>
      </ThemeProvider>
    </AuthProvider>
  );
}

export default App;
