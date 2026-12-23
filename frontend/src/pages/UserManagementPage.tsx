import { useCallback, useEffect, useId, useState, type FormEvent } from 'react';
import { authFetch } from '../lib/api';
import DataTable, { type Column } from '../components/ui/DataTable';
import Badge from '../components/ui/Badge';
import Button from '../components/ui/Button';
import Input from '../components/ui/Input';
import Label from '../components/ui/Label';
import Select from '../components/ui/Select';
import Card from '../components/ui/Card';

interface CurrentUser {
  id: number;
  email: string;
  role: 'admin' | 'superadmin';
  tenant_id: number | null;
  tenant_name: string | null;
  last_used_tenant_id: number | null;
  last_used_tenant_name: string | null;
}

interface ManagedUser {
  id: number;
  email: string;
  role: 'admin' | 'superadmin';
  tenant_id: number | null;
  is_active: boolean;
}

interface Organization {
  id: number;
  name: string;
}

const ROLE_BADGE: Record<string, string> = {
  superadmin: 'sc-badge-warning',
  admin: 'sc-badge-info',
};

// New page — no equivalent in the original static pages. Visible to every
// authenticated user (the only two roles, admin and superadmin, are both
// "admin or above"; the backend's own require_admin_or_above is the real
// gate, same as every other authenticated page here). Permission rules
// (admin can create/edit admins, cannot touch or promote to superadmin)
// are enforced server-side in services/user_service.py; this page also
// disables the corresponding actions in the UI so an admin doesn't hit a
// 403 by clicking something that was never going to work.
export default function UserManagementPage() {
  const [me, setMe] = useState<CurrentUser | null>(null);
  const [users, setUsers] = useState<ManagedUser[]>([]);
  const [organizations, setOrganizations] = useState<Organization[]>([]);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [role, setRole] = useState<'admin' | 'superadmin'>('admin');
  const [tenantId, setTenantId] = useState('');
  const [error, setError] = useState<string | null>(null);
  const emailId = useId();
  const passwordId = useId();
  const roleId = useId();
  const tenantSelectId = useId();
  const switchOrgId = useId();

  const isSuperadmin = me?.role === 'superadmin';

  const loadMe = useCallback(async () => {
    const response = await authFetch('/users/me');
    if (!response.ok) return;
    setMe(await response.json());
  }, []);

  const loadUsers = useCallback(async () => {
    const response = await authFetch('/users');
    if (!response.ok) return;
    setUsers(await response.json());
  }, []);

  const loadOrganizations = useCallback(async () => {
    const response = await authFetch('/organizations');
    if (!response.ok) return; // 403 for a plain admin — fine, they don't need this list
    setOrganizations(await response.json());
  }, []);

  useEffect(() => {
    loadMe();
    loadUsers();
  }, [loadMe, loadUsers]);

  useEffect(() => {
    if (isSuperadmin) loadOrganizations();
  }, [isSuperadmin, loadOrganizations]);

  const organizationName = (id: number | null) => {
    if (id === null) return '—';
    return organizations.find((org) => org.id === id)?.name ?? `#${id}`;
  };

  const canActOn = (target: ManagedUser) => isSuperadmin || target.role !== 'superadmin';

  const handleCreate = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);

    const body: Record<string, unknown> = { email, initial_password: password, role };
    if (isSuperadmin) {
      body.tenant_id = role === 'superadmin' ? null : tenantId ? Number(tenantId) : null;
    } else {
      // An admin's created users always land in the admin's own
      // organization — user_service.create_user rejects anything else,
      // so this is sent explicitly rather than omitted.
      body.tenant_id = me?.tenant_id ?? null;
    }

    const response = await authFetch('/users', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (response.ok) {
      setEmail('');
      setPassword('');
      setRole('admin');
      setTenantId('');
      await loadUsers();
    } else {
      const data = await response.json().catch(() => ({}));
      setError(data.detail || `HTTP ${response.status}`);
    }
  };

  const handleToggleActive = async (user: ManagedUser, isActive: boolean) => {
    await authFetch(`/users/${user.id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ is_active: isActive }),
    });
    await loadUsers();
  };

  const handleDelete = async (user: ManagedUser) => {
    await authFetch(`/users/${user.id}`, { method: 'DELETE' });
    await loadUsers();
  };

  const handleSwitchOrganization = async (value: string) => {
    const response = await authFetch('/users/me/switch-organization', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tenant_id: value ? Number(value) : null }),
    });
    if (response.ok) {
      setMe(await response.json());
      await loadUsers();
    }
  };

  const columns: Column<ManagedUser>[] = [
    { key: 'email', header: 'Email' },
    {
      key: 'role',
      header: 'Role',
      render: (user) => <Badge status={user.role} map={ROLE_BADGE} />,
    },
    {
      key: 'organization',
      header: 'Organization',
      render: (user) => organizationName(user.tenant_id),
    },
    {
      key: 'active',
      header: 'Active',
      render: (user) => (
        <input
          type="checkbox"
          checked={user.is_active}
          disabled={!canActOn(user)}
          onChange={(event) => handleToggleActive(user, event.target.checked)}
        />
      ),
    },
    {
      key: 'actions',
      header: '',
      render: (user) => (
        <Button
          type="button"
          variant="destructive"
          size="sm"
          disabled={!canActOn(user)}
          onClick={() => handleDelete(user)}
        >
          Delete
        </Button>
      ),
    },
  ];

  return (
    <>
      <div>
        <div className="sc-page-title">User Management</div>
        <div className="sc-page-subtitle">
          Who has access to Relay, and what they can do.
        </div>
      </div>

      {isSuperadmin && (
        <Card className="p-4">
          <Label htmlFor={switchOrgId}>Acting as organization</Label>
          <div className="flex items-center gap-3">
            <Select
              id={switchOrgId}
              value={me?.last_used_tenant_id ?? ''}
              onChange={(event) => handleSwitchOrganization(event.target.value)}
            >
              <option value="">All organizations</option>
              {organizations.map((org) => (
                <option key={org.id} value={org.id}>
                  {org.name}
                </option>
              ))}
            </Select>
            <span className="text-sm" style={{ color: 'hsl(var(--muted-foreground))' }}>
              {me?.last_used_tenant_name
                ? `Viewing ${me.last_used_tenant_name} only`
                : 'Viewing every organization'}
            </span>
          </div>
        </Card>
      )}

      <Card className="p-4">
        <div className="sc-label mb-3">Create user</div>
        <form className="flex items-end gap-3" onSubmit={handleCreate}>
          <div>
            <Label htmlFor={emailId}>Email</Label>
            <Input
              id={emailId}
              type="email"
              required
              value={email}
              onChange={(event) => setEmail(event.target.value)}
            />
          </div>
          <div>
            <Label htmlFor={passwordId}>Initial password</Label>
            <Input
              id={passwordId}
              type="password"
              required
              value={password}
              onChange={(event) => setPassword(event.target.value)}
            />
          </div>
          {isSuperadmin && (
            <div>
              <Label htmlFor={roleId}>Role</Label>
              <Select
                id={roleId}
                value={role}
                onChange={(event) => setRole(event.target.value as 'admin' | 'superadmin')}
              >
                <option value="admin">Admin</option>
                <option value="superadmin">Superadmin</option>
              </Select>
            </div>
          )}
          {isSuperadmin && role !== 'superadmin' && (
            <div>
              <Label htmlFor={tenantSelectId}>Organization</Label>
              <Select
                id={tenantSelectId}
                required
                value={tenantId}
                onChange={(event) => setTenantId(event.target.value)}
              >
                <option value="" disabled>
                  Choose an organization
                </option>
                {organizations.map((org) => (
                  <option key={org.id} value={org.id}>
                    {org.name}
                  </option>
                ))}
              </Select>
            </div>
          )}
          <Button type="submit" size="sm">
            Create
          </Button>
          {error && (
            <span className="text-sm" style={{ color: 'hsl(var(--destructive))' }}>
              {error}
            </span>
          )}
        </form>
      </Card>

      <DataTable columns={columns} rows={users} getRowKey={(user) => user.id} />
    </>
  );
}
