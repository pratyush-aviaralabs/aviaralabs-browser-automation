import { FormEvent, useCallback, useEffect, useId, useRef, useState } from 'react';
import { Ban } from 'lucide-react';
import { authFetch } from '../lib/api';
import RequireSuperadmin from '../components/RequireSuperadmin';
import DataTable, { type Column } from '../components/ui/DataTable';
import Badge from '../components/ui/Badge';
import Button from '../components/ui/Button';
import Input from '../components/ui/Input';
import Label from '../components/ui/Label';
import Card from '../components/ui/Card';

interface GmailStatus {
  connected: boolean;
  email?: string;
  connected_at?: string;
  token_expires_at?: string;
  needs_reconnect?: boolean;
}

interface DcCredsStatus {
  configured: boolean;
  username?: string;
  updated_at?: string;
}

interface WebhookKey {
  id: number;
  label: string;
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
  expires_at: string | null;
}

const KEY_STATUS_MAP: Record<string, string> = {
  Active: 'sc-badge-success',
  Expired: 'sc-badge-warning',
  Revoked: 'sc-badge-destructive',
};

function keyStatus(key: WebhookKey): string {
  if (key.revoked_at) return 'Revoked';
  if (key.expires_at && new Date(key.expires_at) <= new Date()) return 'Expired';
  return 'Active';
}

const WEBHOOK_URL = `${window.location.origin}/webhooks/invoices`;

// Ported from backend/dealercenter_agent/web/static/integrations.html (markup
// lines 48-107, script lines 112-297): same four cards (Gmail connection,
// DealerCenter credentials, webhook URL, webhook API keys), same endpoints,
// same create/revoke flow. The webhook-key card's own 403-hiding (lines
// 262-268) is dropped — RequireSuperadmin now gates the whole page, per the
// plan's Global Constraints (the backend 403s the entire Integrations
// surface, not just the webhook-key endpoints), so that check is redundant.
function IntegrationsContent() {
  const usernameId = useId();
  const passwordId = useId();
  const newKeyLabelId = useId();

  const [gmailStatus, setGmailStatus] = useState<GmailStatus | null>(null);
  const [gmailTesting, setGmailTesting] = useState(false);
  const [gmailTestResult, setGmailTestResult] = useState<string | null>(null);
  const [gmailDisconnecting, setGmailDisconnecting] = useState(false);

  const [dcStatus, setDcStatus] = useState<DcCredsStatus | null>(null);
  const [dcUsername, setDcUsername] = useState('');
  const [dcPassword, setDcPassword] = useState('');
  const [dcSaved, setDcSaved] = useState(false);
  const dcSavedTimeoutRef = useRef<ReturnType<typeof setTimeout>>();

  const [webhookCopied, setWebhookCopied] = useState(false);
  const webhookCopiedTimeoutRef = useRef<ReturnType<typeof setTimeout>>();

  const [webhookKeys, setWebhookKeys] = useState<WebhookKey[]>([]);
  const [newKeyLabel, setNewKeyLabel] = useState('');
  const [creatingKey, setCreatingKey] = useState(false);
  const [newKeyValue, setNewKeyValue] = useState<string | null>(null);
  const [newKeyCopied, setNewKeyCopied] = useState(false);
  const newKeyCopiedTimeoutRef = useRef<ReturnType<typeof setTimeout>>();

  const loadGmailStatus = useCallback(async () => {
    const response = await authFetch('/integrations/gmail/status');
    if (!response.ok) return;
    const data = await response.json();
    setGmailStatus(data);
  }, []);

  const loadDcStatus = useCallback(async () => {
    const response = await authFetch('/integrations/dealercenter-credentials/status');
    if (!response.ok) return;
    const data = await response.json();
    setDcStatus(data);
  }, []);

  const loadWebhookKeys = useCallback(async () => {
    const response = await authFetch('/webhook-api-keys');
    if (!response.ok) return;
    const data = await response.json();
    setWebhookKeys(data);
  }, []);

  useEffect(() => {
    loadGmailStatus();
    loadDcStatus();
    loadWebhookKeys();
  }, [loadGmailStatus, loadDcStatus, loadWebhookKeys]);

  const handleGmailConnect = () => {
    // A plain navigation can't carry a custom Authorization header — the
    // JWT travels as a query param instead, same as the original page.
    const token = localStorage.getItem('auth_token');
    window.location.href = `/integrations/gmail/connect?token=${encodeURIComponent(token ?? '')}`;
  };

  const handleGmailDisconnect = async () => {
    setGmailDisconnecting(true);
    await authFetch('/integrations/gmail/disconnect', { method: 'POST' });
    setGmailDisconnecting(false);
    setGmailTestResult(null);
    await loadGmailStatus();
  };

  const handleGmailTest = async () => {
    setGmailTesting(true);
    const response = await authFetch('/integrations/gmail/test', { method: 'POST' });
    const data = await response.json().catch(() => ({}));
    if (response.ok) {
      setGmailTestResult(
        data.latest_match
          ? `Profile: ${data.profile_email} — latest code ${data.latest_match.code} received ${new Date(data.latest_match.received_at).toLocaleString()}`
          : `Profile: ${data.profile_email} — no matching email found`,
      );
    } else {
      setGmailTestResult(`Test failed: ${data.detail || response.status}`);
    }
    setGmailTesting(false);
  };

  const handleDcCredsSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const response = await authFetch('/integrations/dealercenter-credentials', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: dcUsername, password: dcPassword }),
    });
    if (response.ok) {
      setDcUsername('');
      setDcPassword('');
      setDcSaved(true);
      clearTimeout(dcSavedTimeoutRef.current);
      dcSavedTimeoutRef.current = setTimeout(() => setDcSaved(false), 2500);
      await loadDcStatus();
    }
  };

  const handleCopyWebhookUrl = async () => {
    await navigator.clipboard.writeText(WEBHOOK_URL);
    setWebhookCopied(true);
    clearTimeout(webhookCopiedTimeoutRef.current);
    webhookCopiedTimeoutRef.current = setTimeout(() => setWebhookCopied(false), 1500);
  };

  const handleCreateKey = async () => {
    const label = newKeyLabel.trim();
    if (!label) return;
    setCreatingKey(true);
    const response = await authFetch('/webhook-api-keys', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ label }),
    });
    setCreatingKey(false);
    if (!response.ok) return;
    const data = await response.json();
    setNewKeyLabel('');
    setNewKeyValue(data.raw_key);
    await loadWebhookKeys();
  };

  const handleCopyNewKey = async () => {
    if (!newKeyValue) return;
    await navigator.clipboard.writeText(newKeyValue);
    setNewKeyCopied(true);
    clearTimeout(newKeyCopiedTimeoutRef.current);
    newKeyCopiedTimeoutRef.current = setTimeout(() => setNewKeyCopied(false), 1500);
  };

  const handleRevokeKey = async (key: WebhookKey) => {
    await authFetch(`/webhook-api-keys/${key.id}/revoke`, { method: 'POST' });
    await loadWebhookKeys();
  };

  const columns: Column<WebhookKey>[] = [
    { key: 'label', header: 'Label' },
    {
      key: 'created_at',
      header: 'Created',
      render: (key) => (
        <span style={{ color: 'hsl(var(--muted-foreground))' }}>
          {new Date(key.created_at).toLocaleString()}
        </span>
      ),
    },
    {
      key: 'last_used_at',
      header: 'Last used',
      render: (key) => (
        <span style={{ color: 'hsl(var(--muted-foreground))' }}>
          {key.last_used_at ? new Date(key.last_used_at).toLocaleString() : 'Never'}
        </span>
      ),
    },
    {
      key: 'status',
      header: 'Status',
      render: (key) => <Badge status={keyStatus(key)} map={KEY_STATUS_MAP} />,
    },
    {
      key: 'actions',
      header: '',
      render: (key) => (
        <button
          type="button"
          className="sc-row-action"
          title="Revoke"
          aria-label="Revoke"
          disabled={Boolean(key.revoked_at)}
          onClick={() => handleRevokeKey(key)}
          data-no-row-click
        >
          <Ban size={16} />
        </button>
      ),
    },
  ];

  return (
    <>
      <div>
        <div className="sc-page-title">Integrations</div>
        <div className="sc-page-subtitle">
          Connect the Gmail inbox that receives DealerCenter&apos;s MFA codes, and set
          DealerCenter&apos;s own login credentials.
        </div>
      </div>

      <Card className="p-4">
        <div className="sc-label mb-3">Gmail connection</div>
        <div className="text-sm mb-3">
          {gmailStatus &&
            (gmailStatus.connected ? (
              <>
                Connected as {gmailStatus.email} since{' '}
                {gmailStatus.connected_at ? new Date(gmailStatus.connected_at).toLocaleString() : ''}
                {gmailStatus.token_expires_at
                  ? ` — token expires ${new Date(gmailStatus.token_expires_at).toLocaleString()}`
                  : ''}
                {gmailStatus.needs_reconnect && (
                  <span style={{ color: 'hsl(var(--destructive))' }}>
                    {' '}
                    — Gmail revoked access, please reconnect
                  </span>
                )}
              </>
            ) : (
              'Not connected'
            ))}
        </div>
        <div className="flex items-center gap-2">
          <Button size="sm" onClick={handleGmailConnect}>
            {gmailStatus?.connected ? 'Reconnect' : 'Connect'}
          </Button>
          {gmailStatus?.connected && (
            <>
              <Button
                variant="outline"
                size="sm"
                disabled={gmailDisconnecting}
                onClick={handleGmailDisconnect}
              >
                Disconnect
              </Button>
              <Button
                variant="secondary"
                size="sm"
                disabled={gmailTesting}
                onClick={handleGmailTest}
              >
                {gmailTesting ? 'Testing…' : 'Test Connection'}
              </Button>
            </>
          )}
        </div>
        {gmailTestResult && (
          <div
            className="text-xs mt-3 p-2 rounded"
            style={{ background: 'hsl(var(--secondary)/60%)', border: '1px solid hsl(var(--border))' }}
          >
            {gmailTestResult}
          </div>
        )}
      </Card>

      <Card className="p-4">
        <div className="sc-label mb-3">DealerCenter credentials</div>
        <div className="text-sm mb-3">
          {dcStatus &&
            (dcStatus.configured
              ? `Current username: ${dcStatus.username} (updated ${dcStatus.updated_at ? new Date(dcStatus.updated_at).toLocaleString() : ''})`
              : 'Using .env fallback — nothing saved here yet')}
        </div>
        <form className="flex items-end gap-3" onSubmit={handleDcCredsSubmit}>
          <div>
            <Label htmlFor={usernameId}>Username</Label>
            <Input
              id={usernameId}
              name="username"
              type="text"
              required
              value={dcUsername}
              onChange={(event) => setDcUsername(event.target.value)}
            />
          </div>
          <div>
            <Label htmlFor={passwordId}>Password</Label>
            <Input
              id={passwordId}
              name="password"
              type="password"
              required
              value={dcPassword}
              onChange={(event) => setDcPassword(event.target.value)}
            />
          </div>
          <Button type="submit" size="sm">
            Save
          </Button>
        </form>
        {dcSaved && (
          <div className="text-xs mt-2" style={{ color: 'hsl(var(--success))' }}>
            Saved.
          </div>
        )}
      </Card>

      <Card className="p-4">
        <div className="sc-label mb-2">
          Ingestion webhook — share this URL with the sender; invoices POSTed here show up below
        </div>
        <div className="flex items-center gap-2">
          <Input readOnly value={WEBHOOK_URL} className="flex-1 font-mono text-xs" />
          <Button variant="secondary" size="sm" onClick={handleCopyWebhookUrl}>
            {webhookCopied ? 'Copied!' : 'Copy'}
          </Button>
        </div>
      </Card>

      <Card className="p-4">
        <div className="sc-label mb-2">
          Webhook API keys — the sender must send one of these in the{' '}
          <code>X-Webhook-Api-Key</code> header
        </div>
        <div className="flex items-center gap-2 mb-3">
          <Label htmlFor={newKeyLabelId} className="sr-only">
            New key label
          </Label>
          <Input
            id={newKeyLabelId}
            type="text"
            placeholder="Label, e.g. DealerCenter"
            value={newKeyLabel}
            onChange={(event) => setNewKeyLabel(event.target.value)}
          />
          <Button size="sm" disabled={creatingKey} onClick={handleCreateKey}>
            Create key
          </Button>
        </div>
        {newKeyValue && (
          <div
            className="text-xs mb-3 p-2 rounded flex items-center gap-2"
            style={{ background: 'hsl(var(--success)/10%)', border: '1px solid hsl(var(--success)/30%)' }}
          >
            <span>New key (copy it now — it won&apos;t be shown again):</span>
            <code className="font-mono">{newKeyValue}</code>
            <Button variant="outline" size="sm" onClick={handleCopyNewKey}>
              {newKeyCopied ? 'Copied!' : 'Copy'}
            </Button>
          </div>
        )}
        <DataTable columns={columns} rows={webhookKeys} getRowKey={(key) => key.id} />
      </Card>
    </>
  );
}

export default function IntegrationsPage() {
  const check = useCallback(async () => {
    const response = await authFetch('/integrations/gmail/status');
    return response.status !== 403;
  }, []);

  return (
    <RequireSuperadmin check={check}>
      <IntegrationsContent />
    </RequireSuperadmin>
  );
}
