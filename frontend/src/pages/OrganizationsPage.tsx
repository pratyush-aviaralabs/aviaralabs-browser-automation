import { useCallback, useEffect, useId, useState, type FormEvent } from 'react';
import { authFetch } from '../lib/api';
import RequireSuperadmin from '../components/RequireSuperadmin';
import DataTable, { type Column } from '../components/ui/DataTable';
import InlineEditCell from '../components/ui/InlineEditCell';
import Button from '../components/ui/Button';
import Input from '../components/ui/Input';
import Label from '../components/ui/Label';
import Card from '../components/ui/Card';

interface Organization {
  id: number;
  name: string;
}

// Ported from backend/dealercenter_agent/web/static/organizations.html
// (create-form markup lines 48-57, table markup lines 59-72, behavior
// lines 76-167): same endpoints, same create/rename flow. The name cell's
// text + pencil button + inline input (lines 89-90) is now InlineEditCell;
// the 403 fallback (lines 80-83) is RequireSuperadmin's own fallback.
function OrganizationsContent() {
  const [organizations, setOrganizations] = useState<Organization[]>([]);
  const [name, setName] = useState('');
  const nameId = useId();

  const loadOrgs = useCallback(async () => {
    const response = await authFetch('/organizations');
    if (!response.ok) return;
    const data = await response.json();
    setOrganizations(data);
  }, []);

  useEffect(() => {
    loadOrgs();
  }, [loadOrgs]);

  const handleCreate = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const response = await authFetch('/organizations', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name }),
    });
    if (response.ok) {
      setName('');
      await loadOrgs();
    }
  };

  const handleRename = async (org: Organization, newName: string) => {
    const response = await authFetch(`/organizations/${org.id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: newName }),
    });
    if (response.ok) {
      setOrganizations((prev) =>
        prev.map((item) => (item.id === org.id ? { ...item, name: newName } : item)),
      );
    }
  };

  const columns: Column<Organization>[] = [
    {
      key: 'id',
      header: 'ID',
      render: (org) => <span style={{ color: 'hsl(var(--muted-foreground))' }}>{org.id}</span>,
    },
    {
      key: 'name',
      header: 'Name',
      render: (org) => (
        <InlineEditCell value={org.name} onSave={(newName) => handleRename(org, newName)} />
      ),
    },
  ];

  return (
    <>
      <div>
        <div className="sc-page-title">Organizations</div>
        <div className="sc-page-subtitle">
          Superadmin only — the dealer organizations using Relay.
        </div>
      </div>

      <Card className="p-4">
        <div className="sc-label mb-3">Create organization</div>
        <form className="flex items-end gap-3" onSubmit={handleCreate}>
          <div>
            <Label htmlFor={nameId}>Name</Label>
            <Input
              id={nameId}
              name="name"
              type="text"
              required
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </div>
          <Button type="submit" size="sm">
            Create
          </Button>
        </form>
      </Card>

      <DataTable columns={columns} rows={organizations} getRowKey={(org) => org.id} />
    </>
  );
}

export default function OrganizationsPage() {
  const check = useCallback(async () => {
    const response = await authFetch('/organizations');
    return response.status !== 403;
  }, []);

  return (
    <RequireSuperadmin check={check}>
      <OrganizationsContent />
    </RequireSuperadmin>
  );
}
