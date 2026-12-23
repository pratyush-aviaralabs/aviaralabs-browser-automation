import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { authFetch } from '../lib/api';
import DataTable, { type Column } from '../components/ui/DataTable';
import Badge from '../components/ui/Badge';
import Button from '../components/ui/Button';
import Input from '../components/ui/Input';
import Label from '../components/ui/Label';
import Card from '../components/ui/Card';

interface WorkflowConfig {
  store_name: string;
  webhook_url: string;
  report_type: string;
}

interface Workflow {
  integration_type: 'dealercenter' | 'flowhub';
  workflow_key: string;
  display_name: string;
  is_active: boolean;
  steps: string[];
  config: WorkflowConfig | null;
}

const INTEGRATION_LABEL: Record<Workflow['integration_type'], string> = {
  dealercenter: 'DealerCenter',
  flowhub: 'Flowhub',
};

export default function WorkflowsPage() {
  const [workflows, setWorkflows] = useState<Workflow[]>([]);
  const [loading, setLoading] = useState(true);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);

  const [storeName, setStoreName] = useState('');
  const [webhookUrl, setWebhookUrl] = useState('');
  const [signingSecret, setSigningSecret] = useState('');
  const [saved, setSaved] = useState(false);
  const savedTimeoutRef = useRef<ReturnType<typeof setTimeout>>();

  const loadWorkflows = useCallback(async () => {
    setLoading(true);
    const response = await authFetch('/workflows');
    if (!response.ok) {
      setLoading(false);
      return;
    }
    const data: Workflow[] = await response.json();
    setWorkflows(data);
    setLoading(false);
  }, []);

  useEffect(() => {
    loadWorkflows();
  }, [loadWorkflows]);

  const selected = workflows.find((w) => w.workflow_key === selectedKey) ?? null;

  const handleSelect = (workflow: Workflow) => {
    setSelectedKey(workflow.workflow_key);
    setSaved(false);
    if (workflow.config) {
      setStoreName(workflow.config.store_name);
      setWebhookUrl(workflow.config.webhook_url);
      setSigningSecret('');
    }
  };

  const handleSaveConfig = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!selected) return;
    const response = await authFetch(`/integrations/flowhub/workflows/${selected.workflow_key}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ store_name: storeName, webhook_url: webhookUrl, signing_secret: signingSecret || undefined }),
    });
    if (response.ok) {
      setSigningSecret('');
      setSaved(true);
      clearTimeout(savedTimeoutRef.current);
      savedTimeoutRef.current = setTimeout(() => setSaved(false), 2500);
      await loadWorkflows();
    }
  };

  const columns: Column<Workflow>[] = [
    {
      key: 'display_name',
      header: 'Workflow',
      render: (w) => <span className="font-medium">{w.display_name}</span>,
    },
    {
      key: 'integration_type',
      header: 'Integration',
      render: (w) => INTEGRATION_LABEL[w.integration_type],
    },
    {
      key: 'is_active',
      header: 'Status',
      render: (w) => <Badge status={w.is_active ? 'configured' : 'inactive'} map={{ configured: 'sc-badge-success', inactive: 'sc-badge-muted' }} />,
    },
  ];

  return (
    <>
      <div>
        <div className="sc-page-title">Workflows</div>
        <div className="sc-page-subtitle">What workflows this org has, and what steps each one runs.</div>
      </div>

      <DataTable columns={columns} rows={workflows} getRowKey={(w) => w.workflow_key} loading={loading} onRowClick={handleSelect} />

      {selected && (
        <Card className="p-4">
          <div className="font-medium text-sm mb-3">{selected.display_name} — steps</div>
          <ol className="flex flex-col gap-1 mb-4">
            {selected.steps.map((step, i) => (
              <li key={step} className="text-sm" style={{ color: 'hsl(var(--muted-foreground))' }}>
                {i + 1}. <span>{step}</span>
              </li>
            ))}
          </ol>

          {selected.config && (
            <form className="flex items-end gap-3 flex-wrap" onSubmit={handleSaveConfig}>
              <div>
                <Label htmlFor="workflow-store-name">Store Name</Label>
                <Input
                  id="workflow-store-name"
                  value={storeName}
                  onChange={(event) => setStoreName(event.target.value)}
                  required
                />
              </div>
              <div>
                <Label htmlFor="workflow-webhook-url">Webhook URL</Label>
                <Input
                  id="workflow-webhook-url"
                  value={webhookUrl}
                  onChange={(event) => setWebhookUrl(event.target.value)}
                  required
                />
              </div>
              <div>
                <Label htmlFor="workflow-signing-secret">Signing secret (optional)</Label>
                <Input
                  id="workflow-signing-secret"
                  type="password"
                  value={signingSecret}
                  onChange={(event) => setSigningSecret(event.target.value)}
                />
              </div>
              <Button type="submit" size="sm">
                Save
              </Button>
              {saved && (
                <span className="text-xs" style={{ color: 'hsl(var(--success))' }}>
                  Saved.
                </span>
              )}
            </form>
          )}
        </Card>
      )}
    </>
  );
}
