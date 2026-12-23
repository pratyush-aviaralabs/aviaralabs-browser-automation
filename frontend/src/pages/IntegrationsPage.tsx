import { useCallback, useEffect, useId, useRef, useState, type FormEvent } from 'react';
import { Ban, Car, CheckCircle2, Mail, Plug, Sparkles, Wand2, Webhook } from 'lucide-react';
import { authFetch } from '../lib/api';
import DataTable, { type Column } from '../components/ui/DataTable';
import Badge from '../components/ui/Badge';
import Button from '../components/ui/Button';
import Input from '../components/ui/Input';
import Label from '../components/ui/Label';
import Select from '../components/ui/Select';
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

interface FlowhubStatus {
  configured: boolean;
  username?: string | null;
  webhook_configured: boolean;
}

interface FlowhubWorkflowSchedule {
  frequency_unit: string;
  time_of_day: string;
  timezone: string;
  next_run_at: string | null;
  is_active: boolean;
}

interface FlowhubWorkflow {
  workflow_key: string;
  display_name: string;
  report_type: string;
  store_name: string;
  webhook_url: string;
  is_active: boolean;
  schedule: FlowhubWorkflowSchedule | null;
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

// Visual redesign of the original four-card layout (same endpoints, same
// create/revoke/connect flow — see git history for the prior, plainer
// version) into a tile-based "Connected Integrations" grid plus a unified
// Webhooks card, matching a design reference. Deliberately real, not
// decorative: only Gmail and DealerCenter are actual integrations this
// app has, and the Webhooks section describes the real inbound model
// (external senders POST to one URL, authenticated by an API key) rather
// than the outbound "event triggers" a generic integrations mockup
// usually shows.
function IntegrationsContent() {
  const usernameId = useId();
  const passwordId = useId();
  const newKeyLabelId = useId();
  const flowhubUsernameId = useId();
  const flowhubPasswordId = useId();
  const flowhubWebhookUrlId = useId();
  const flowhubWebhookSecretId = useId();
  const recStoreNameId = useId();
  const recWebhookUrlId = useId();
  const recSigningSecretId = useId();
  const recTimeOfDayId = useId();
  const recTimezoneId = useId();
  const medStoreNameId = useId();
  const medWebhookUrlId = useId();
  const medSigningSecretId = useId();
  const medTimeOfDayId = useId();
  const medTimezoneId = useId();

  // Resolved via the same gmail/status 403-check the page used to gate
  // itself with entirely — now it only hides the superadmin-only
  // sections (Gmail, DealerCenter, Webhooks), not the whole page, so a
  // plain admin still reaches this page and sees their own Flowhub tile.
  const [isSuperadmin, setIsSuperadmin] = useState<boolean | null>(null);

  const [gmailStatus, setGmailStatus] = useState<GmailStatus | null>(null);
  const [gmailExpanded, setGmailExpanded] = useState(false);
  const [gmailTesting, setGmailTesting] = useState(false);
  const [gmailTestResult, setGmailTestResult] = useState<string | null>(null);
  const [gmailDisconnecting, setGmailDisconnecting] = useState(false);

  const [dcStatus, setDcStatus] = useState<DcCredsStatus | null>(null);
  const [dcExpanded, setDcExpanded] = useState(false);
  const [dcUsername, setDcUsername] = useState('');
  const [dcPassword, setDcPassword] = useState('');
  const [dcSaved, setDcSaved] = useState(false);
  const dcSavedTimeoutRef = useRef<ReturnType<typeof setTimeout>>();

  const [flowhubStatus, setFlowhubStatus] = useState<FlowhubStatus | null>(null);
  const [flowhubExpanded, setFlowhubExpanded] = useState(false);
  const [flowhubUsername, setFlowhubUsername] = useState('');
  const [flowhubPassword, setFlowhubPassword] = useState('');
  const [flowhubSaved, setFlowhubSaved] = useState(false);
  const flowhubSavedTimeoutRef = useRef<ReturnType<typeof setTimeout>>();
  const [flowhubWebhookUrl, setFlowhubWebhookUrl] = useState('');
  const [flowhubWebhookSecret, setFlowhubWebhookSecret] = useState('');
  const [flowhubWebhookSaved, setFlowhubWebhookSaved] = useState(false);
  const flowhubWebhookSavedTimeoutRef = useRef<ReturnType<typeof setTimeout>>();
  const [flowhubRunning, setFlowhubRunning] = useState(false);
  const [flowhubRunResult, setFlowhubRunResult] = useState<string | null>(null);

  // Report-workflow config (accounting_rec / accounting_med) — one
  // frequency unit, DAY, covers the real use case (a fixed daily
  // pull); the backend supports HOUR/WEEK/MONTH too, but this form
  // only exposes what the design actually asks for.
  const [recStoreName, setRecStoreName] = useState('');
  const [recWebhookUrl, setRecWebhookUrl] = useState('');
  const [recSigningSecret, setRecSigningSecret] = useState('');
  const [recWorkflowSaved, setRecWorkflowSaved] = useState(false);
  const recWorkflowSavedTimeoutRef = useRef<ReturnType<typeof setTimeout>>();
  const [recTimeOfDay, setRecTimeOfDay] = useState('');
  const [recTimezone, setRecTimezone] = useState('');
  const [recNextRunAt, setRecNextRunAt] = useState<string | null>(null);

  const [medStoreName, setMedStoreName] = useState('');
  const [medWebhookUrl, setMedWebhookUrl] = useState('');
  const [medSigningSecret, setMedSigningSecret] = useState('');
  const [medWorkflowSaved, setMedWorkflowSaved] = useState(false);
  const medWorkflowSavedTimeoutRef = useRef<ReturnType<typeof setTimeout>>();
  const [medTimeOfDay, setMedTimeOfDay] = useState('');
  const [medTimezone, setMedTimezone] = useState('');
  const [medNextRunAt, setMedNextRunAt] = useState<string | null>(null);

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
    setIsSuperadmin(response.status !== 403);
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

  const loadFlowhubStatus = useCallback(async () => {
    const response = await authFetch('/integrations/flowhub/status');
    if (!response.ok) return;
    const data = await response.json();
    setFlowhubStatus(data);
  }, []);

  const loadFlowhubWorkflows = useCallback(async () => {
    const response = await authFetch('/integrations/flowhub/workflows');
    if (!response.ok) return;
    const data: FlowhubWorkflow[] = await response.json();
    if (!Array.isArray(data)) return;
    const rec = data.find((w) => w.workflow_key === 'accounting_rec');
    if (rec) {
      setRecStoreName(rec.store_name);
      setRecWebhookUrl(rec.webhook_url);
      if (rec.schedule) {
        setRecTimeOfDay(rec.schedule.time_of_day);
        setRecTimezone(rec.schedule.timezone);
        setRecNextRunAt(rec.schedule.next_run_at);
      }
    }
    const med = data.find((w) => w.workflow_key === 'accounting_med');
    if (med) {
      setMedStoreName(med.store_name);
      setMedWebhookUrl(med.webhook_url);
      if (med.schedule) {
        setMedTimeOfDay(med.schedule.time_of_day);
        setMedTimezone(med.schedule.timezone);
        setMedNextRunAt(med.schedule.next_run_at);
      }
    }
  }, []);

  useEffect(() => {
    loadGmailStatus();
    loadDcStatus();
    loadWebhookKeys();
    loadFlowhubStatus();
    loadFlowhubWorkflows();
  }, [loadGmailStatus, loadDcStatus, loadWebhookKeys, loadFlowhubStatus, loadFlowhubWorkflows]);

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

  const handleFlowhubCredsSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const response = await authFetch('/integrations/flowhub/credentials', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: flowhubUsername, password: flowhubPassword }),
    });
    if (response.ok) {
      setFlowhubUsername('');
      setFlowhubPassword('');
      setFlowhubSaved(true);
      clearTimeout(flowhubSavedTimeoutRef.current);
      flowhubSavedTimeoutRef.current = setTimeout(() => setFlowhubSaved(false), 2500);
      await loadFlowhubStatus();
    }
  };

  const handleFlowhubWebhookSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const response = await authFetch('/integrations/flowhub/webhook', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url: flowhubWebhookUrl, signing_secret: flowhubWebhookSecret || undefined }),
    });
    if (response.ok) {
      setFlowhubWebhookSaved(true);
      clearTimeout(flowhubWebhookSavedTimeoutRef.current);
      flowhubWebhookSavedTimeoutRef.current = setTimeout(() => setFlowhubWebhookSaved(false), 2500);
      await loadFlowhubStatus();
    }
  };

  const handleRecWorkflowSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const response = await authFetch('/integrations/flowhub/workflows/accounting_rec', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ store_name: recStoreName, webhook_url: recWebhookUrl, signing_secret: recSigningSecret || undefined }),
    });
    if (response.ok) {
      setRecSigningSecret('');
      setRecWorkflowSaved(true);
      clearTimeout(recWorkflowSavedTimeoutRef.current);
      recWorkflowSavedTimeoutRef.current = setTimeout(() => setRecWorkflowSaved(false), 2500);
      await loadFlowhubWorkflows();
    }
  };

  const handleMedWorkflowSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const response = await authFetch('/integrations/flowhub/workflows/accounting_med', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ store_name: medStoreName, webhook_url: medWebhookUrl, signing_secret: medSigningSecret || undefined }),
    });
    if (response.ok) {
      setMedSigningSecret('');
      setMedWorkflowSaved(true);
      clearTimeout(medWorkflowSavedTimeoutRef.current);
      medWorkflowSavedTimeoutRef.current = setTimeout(() => setMedWorkflowSaved(false), 2500);
      await loadFlowhubWorkflows();
    }
  };

  const handleRecScheduleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const response = await authFetch('/integrations/flowhub/workflows/accounting_rec/schedule', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ frequency_unit: 'DAY', time_of_day: recTimeOfDay, timezone: recTimezone }),
    });
    if (response.ok) {
      const data = await response.json();
      setRecNextRunAt(data.next_run_at);
    }
  };

  const handleMedScheduleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const response = await authFetch('/integrations/flowhub/workflows/accounting_med/schedule', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ frequency_unit: 'DAY', time_of_day: medTimeOfDay, timezone: medTimezone }),
    });
    if (response.ok) {
      const data = await response.json();
      setMedNextRunAt(data.next_run_at);
    }
  };

  const handleFlowhubRun = async () => {
    setFlowhubRunning(true);
    setFlowhubRunResult(null);
    const response = await authFetch('/integrations/flowhub/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({}),
    });
    const data = await response.json().catch(() => ({}));
    setFlowhubRunning(false);
    setFlowhubRunResult(response.ok ? `Started run #${data.run_id}.` : `Failed to start run: ${data.detail || response.status}`);
  };

  const connectedCount =
    (gmailStatus?.connected ? 1 : 0) + (dcStatus?.configured ? 1 : 0) + (flowhubStatus?.configured ? 1 : 0);
  const connectableCount = isSuperadmin ? 3 : 1;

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
          style={{ opacity: 1 }}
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
      <div className="flex items-start justify-between gap-4">
        <div>
          <div className="sc-page-title">Integrations</div>
          <div className="sc-page-subtitle">
            Connect the Gmail inbox that receives DealerCenter&apos;s MFA codes, set
            DealerCenter&apos;s own login credentials, and manage inbound invoice webhooks.
          </div>
        </div>
      </div>

      {/* Hero banner — decorative only, no data of its own. */}
      <Card
        className="p-6 flex items-center justify-between gap-4"
        style={{
          background: 'linear-gradient(135deg, hsl(var(--primary)/12%), hsl(var(--primary)/3%))',
          borderColor: 'hsl(var(--primary)/25%)',
        }}
      >
        <div className="flex items-center gap-4">
          <div
            className="flex items-center justify-center rounded-full"
            style={{ width: '2.75rem', height: '2.75rem', background: 'hsl(var(--primary)/18%)' }}
          >
            <Sparkles style={{ color: 'hsl(var(--primary))' }} />
          </div>
          <div>
            <div className="font-semibold" style={{ fontSize: '1.0625rem' }}>
              Power your workflows with seamless integrations
            </div>
            <div className="text-sm" style={{ color: 'hsl(var(--muted-foreground))' }}>
              Connect Gmail and DealerCenter, then manage who can send invoices into Relay.
            </div>
          </div>
        </div>
      </Card>

      {/* Connected Integrations — real tiles only. */}
      <Card className="p-4">
        <div className="flex items-center justify-between mb-1">
          <div className="flex items-center gap-2">
            <span
              className="inline-block rounded-full"
              style={{ width: '0.5rem', height: '0.5rem', background: 'hsl(var(--success))' }}
            />
            <span className="sc-label mb-0">Connected Integrations</span>
          </div>
          <span className="text-xs" style={{ color: 'hsl(var(--muted-foreground))' }}>
            {connectedCount} of {connectableCount} connected
          </span>
        </div>
        <div className="sc-page-subtitle mb-3">Manage your connected tools and credentials.</div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
          {isSuperadmin && (
          <>
          <IntegrationTile
            icon={<Mail size={20} style={{ color: '#EA4335' }} />}
            name="Gmail"
            connected={Boolean(gmailStatus?.connected)}
            statusLine={
              gmailStatus?.connected && gmailStatus.connected_at
                ? `Connected • ${new Date(gmailStatus.connected_at).toLocaleDateString()}`
                : 'Not connected'
            }
            expanded={gmailExpanded}
            onToggle={() => setGmailExpanded((prev) => !prev)}
          >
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
          </IntegrationTile>

          <IntegrationTile
            icon={<Car size={20} style={{ color: 'hsl(var(--info))' }} />}
            name="DealerCenter"
            connected={Boolean(dcStatus?.configured)}
            statusLine={
              dcStatus?.configured && dcStatus.updated_at
                ? `Configured • ${new Date(dcStatus.updated_at).toLocaleDateString()}`
                : 'Not configured'
            }
            expanded={dcExpanded}
            onToggle={() => setDcExpanded((prev) => !prev)}
          >
            <div className="text-sm mb-3">
              {dcStatus &&
                (dcStatus.configured
                  ? `Current username: ${dcStatus.username} (updated ${dcStatus.updated_at ? new Date(dcStatus.updated_at).toLocaleString() : ''})`
                  : 'Using .env fallback — nothing saved here yet')}
            </div>
            <form className="flex items-end gap-3 flex-wrap" onSubmit={handleDcCredsSubmit}>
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
          </IntegrationTile>
          </>
          )}

          {/* Flowhub — a real, self-serve integration: any admin can
          connect their own org's Flowhub login and outbound webhook,
          independent of the superadmin-only sections above. */}
          <IntegrationTile
            icon={<Wand2 size={20} style={{ color: 'hsl(var(--muted-foreground))' }} />}
            name="Flowhub"
            connected={Boolean(flowhubStatus?.configured)}
            statusLine={flowhubStatus?.configured ? `Connected as ${flowhubStatus.username}` : 'Not connected'}
            expanded={flowhubExpanded}
            onToggle={() => setFlowhubExpanded((prev) => !prev)}
          >
            <div className="text-sm mb-3">
              {flowhubStatus && (flowhubStatus.configured ? `Current username: ${flowhubStatus.username}` : 'No credentials saved yet')}
            </div>
            <form className="flex items-end gap-3 flex-wrap" onSubmit={handleFlowhubCredsSubmit}>
              <div>
                <Label htmlFor={flowhubUsernameId}>Flowhub Username</Label>
                <Input
                  id={flowhubUsernameId}
                  name="flowhub-username"
                  type="text"
                  required
                  value={flowhubUsername}
                  onChange={(event) => setFlowhubUsername(event.target.value)}
                />
              </div>
              <div>
                <Label htmlFor={flowhubPasswordId}>Flowhub Password</Label>
                <Input
                  id={flowhubPasswordId}
                  name="flowhub-password"
                  type="password"
                  required
                  value={flowhubPassword}
                  onChange={(event) => setFlowhubPassword(event.target.value)}
                />
              </div>
              <Button type="submit" size="sm">
                Save
              </Button>
            </form>
            {flowhubSaved && (
              <div className="text-xs mt-2" style={{ color: 'hsl(var(--success))' }}>
                Saved.
              </div>
            )}

            <div className="text-xs mt-4 mb-1" style={{ color: 'hsl(var(--muted-foreground))' }}>
              Outbound webhook — where this integration's run results are sent.
            </div>
            <form className="flex items-end gap-3 flex-wrap" onSubmit={handleFlowhubWebhookSubmit}>
              <div>
                <Label htmlFor={flowhubWebhookUrlId}>Webhook URL</Label>
                <Input
                  id={flowhubWebhookUrlId}
                  name="flowhub-webhook-url"
                  type="text"
                  required
                  value={flowhubWebhookUrl}
                  onChange={(event) => setFlowhubWebhookUrl(event.target.value)}
                />
              </div>
              <div>
                <Label htmlFor={flowhubWebhookSecretId}>Signing secret (optional)</Label>
                <Input
                  id={flowhubWebhookSecretId}
                  name="flowhub-webhook-secret"
                  type="password"
                  value={flowhubWebhookSecret}
                  onChange={(event) => setFlowhubWebhookSecret(event.target.value)}
                />
              </div>
              <Button type="submit" size="sm">
                Save
              </Button>
            </form>
            {flowhubWebhookSaved && (
              <div className="text-xs mt-2" style={{ color: 'hsl(var(--success))' }}>
                Saved.
              </div>
            )}

            <div className="mt-4">
              <Button size="sm" variant="secondary" disabled={!flowhubStatus?.configured || flowhubRunning} onClick={handleFlowhubRun}>
                {flowhubRunning ? 'Running…' : 'Run now'}
              </Button>
              {flowhubRunResult && (
                <div className="text-xs mt-2" style={{ color: 'hsl(var(--muted-foreground))' }}>
                  {flowhubRunResult}
                </div>
              )}
            </div>

            <div className="text-xs mt-4 mb-1" style={{ color: 'hsl(var(--muted-foreground))' }}>
              Report workflows — each pulls Accounting figures + a Category Sales CSV for one store/type, on a daily schedule.
            </div>

            <div className="mt-2 p-3 rounded" style={{ border: '1px solid hsl(var(--border))' }}>
              <div className="font-medium text-sm mb-2">Accounting (Rec)</div>
              <form className="flex items-end gap-3 flex-wrap" onSubmit={handleRecWorkflowSubmit}>
                <div>
                  <Label htmlFor={recStoreNameId}>Rec Store Name</Label>
                  <Input
                    id={recStoreNameId}
                    name="rec-store-name"
                    type="text"
                    required
                    value={recStoreName}
                    onChange={(event) => setRecStoreName(event.target.value)}
                  />
                </div>
                <div>
                  <Label htmlFor={recWebhookUrlId}>Rec Webhook URL</Label>
                  <Input
                    id={recWebhookUrlId}
                    name="rec-webhook-url"
                    type="text"
                    required
                    value={recWebhookUrl}
                    onChange={(event) => setRecWebhookUrl(event.target.value)}
                  />
                </div>
                <div>
                  <Label htmlFor={recSigningSecretId}>Rec Signing secret (optional)</Label>
                  <Input
                    id={recSigningSecretId}
                    name="rec-signing-secret"
                    type="password"
                    value={recSigningSecret}
                    onChange={(event) => setRecSigningSecret(event.target.value)}
                  />
                </div>
                <Button type="submit" size="sm">
                  Save Rec Workflow
                </Button>
              </form>
              {recWorkflowSaved && (
                <div className="text-xs mt-2" style={{ color: 'hsl(var(--success))' }}>
                  Rec workflow saved.
                </div>
              )}

              <form className="flex items-end gap-3 flex-wrap mt-3" onSubmit={handleRecScheduleSubmit}>
                <div>
                  <Label htmlFor={`${recStoreNameId}-frequency`}>Rec Frequency</Label>
                  <Select id={`${recStoreNameId}-frequency`} name="rec-frequency" value="DAY" disabled>
                    <option value="DAY">Daily</option>
                  </Select>
                </div>
                <div>
                  <Label htmlFor={recTimeOfDayId}>Rec Time of Day</Label>
                  <Input
                    id={recTimeOfDayId}
                    name="rec-time-of-day"
                    type="time"
                    required
                    value={recTimeOfDay}
                    onChange={(event) => setRecTimeOfDay(event.target.value)}
                  />
                </div>
                <div>
                  <Label htmlFor={recTimezoneId}>Rec Timezone</Label>
                  <Input
                    id={recTimezoneId}
                    name="rec-timezone"
                    type="text"
                    required
                    value={recTimezone}
                    onChange={(event) => setRecTimezone(event.target.value)}
                  />
                </div>
                <Button type="submit" size="sm" variant="secondary">
                  Save Rec Schedule
                </Button>
              </form>
              {recNextRunAt && (
                <div className="text-xs mt-2" style={{ color: 'hsl(var(--muted-foreground))' }}>
                  Next run: {new Date(recNextRunAt).toLocaleString()}
                </div>
              )}
            </div>

            <div className="mt-3 p-3 rounded" style={{ border: '1px solid hsl(var(--border))' }}>
              <div className="font-medium text-sm mb-2">Accounting (Med)</div>
              <form className="flex items-end gap-3 flex-wrap" onSubmit={handleMedWorkflowSubmit}>
                <div>
                  <Label htmlFor={medStoreNameId}>Med Store Name</Label>
                  <Input
                    id={medStoreNameId}
                    name="med-store-name"
                    type="text"
                    required
                    value={medStoreName}
                    onChange={(event) => setMedStoreName(event.target.value)}
                  />
                </div>
                <div>
                  <Label htmlFor={medWebhookUrlId}>Med Webhook URL</Label>
                  <Input
                    id={medWebhookUrlId}
                    name="med-webhook-url"
                    type="text"
                    required
                    value={medWebhookUrl}
                    onChange={(event) => setMedWebhookUrl(event.target.value)}
                  />
                </div>
                <div>
                  <Label htmlFor={medSigningSecretId}>Med Signing secret (optional)</Label>
                  <Input
                    id={medSigningSecretId}
                    name="med-signing-secret"
                    type="password"
                    value={medSigningSecret}
                    onChange={(event) => setMedSigningSecret(event.target.value)}
                  />
                </div>
                <Button type="submit" size="sm">
                  Save Med Workflow
                </Button>
              </form>
              {medWorkflowSaved && (
                <div className="text-xs mt-2" style={{ color: 'hsl(var(--success))' }}>
                  Med workflow saved.
                </div>
              )}

              <form className="flex items-end gap-3 flex-wrap mt-3" onSubmit={handleMedScheduleSubmit}>
                <div>
                  <Label htmlFor={`${medStoreNameId}-frequency`}>Med Frequency</Label>
                  <Select id={`${medStoreNameId}-frequency`} name="med-frequency" value="DAY" disabled>
                    <option value="DAY">Daily</option>
                  </Select>
                </div>
                <div>
                  <Label htmlFor={medTimeOfDayId}>Med Time of Day</Label>
                  <Input
                    id={medTimeOfDayId}
                    name="med-time-of-day"
                    type="time"
                    required
                    value={medTimeOfDay}
                    onChange={(event) => setMedTimeOfDay(event.target.value)}
                  />
                </div>
                <div>
                  <Label htmlFor={medTimezoneId}>Med Timezone</Label>
                  <Input
                    id={medTimezoneId}
                    name="med-timezone"
                    type="text"
                    required
                    value={medTimezone}
                    onChange={(event) => setMedTimezone(event.target.value)}
                  />
                </div>
                <Button type="submit" size="sm" variant="secondary">
                  Save Med Schedule
                </Button>
              </form>
              {medNextRunAt && (
                <div className="text-xs mt-2" style={{ color: 'hsl(var(--muted-foreground))' }}>
                  Next run: {new Date(medNextRunAt).toLocaleString()}
                </div>
              )}
            </div>
          </IntegrationTile>
        </div>
      </Card>

      {/* Webhooks — real, inbound model: external senders POST invoices to
      this one URL, authenticated by one of the API keys below. */}
      {isSuperadmin && (
      <>
      <Card className="p-4">
        <div className="flex items-center gap-2 mb-1">
          <Webhook size={18} style={{ color: 'hsl(var(--primary))' }} />
          <span className="sc-label mb-0">Webhooks</span>
        </div>
        <div className="sc-page-subtitle mb-3">
          External services send invoice data here — each sender authenticates with its own API key.
        </div>

        <div
          className="flex items-center gap-2 p-3 rounded mb-4"
          style={{ background: 'hsl(var(--secondary)/40%)', border: '1px solid hsl(var(--border))' }}
        >
          <Input readOnly value={WEBHOOK_URL} className="flex-1 font-mono text-xs" />
          <Button variant="secondary" size="sm" onClick={handleCopyWebhookUrl}>
            {webhookCopied ? 'Copied!' : 'Copy'}
          </Button>
        </div>

        <div className="flex items-center gap-2 mb-3">
          <Input
            id={newKeyLabelId}
            type="text"
            placeholder="Label, e.g. DealerCenter"
            aria-label="New key label"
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
        <div className="text-xs mb-2" style={{ color: 'hsl(var(--muted-foreground))' }}>
          The sender must send one of these in the <code>X-Webhook-Api-Key</code> header.
        </div>
        <DataTable columns={columns} rows={webhookKeys} getRowKey={(key) => key.id} />
      </Card>

      {/* How it works — explains the real flow, not a generic template. */}
      <Card
        className="p-5"
        style={{
          background: 'linear-gradient(135deg, hsl(var(--primary)/8%), transparent)',
          borderColor: 'hsl(var(--primary)/20%)',
        }}
      >
        <div className="flex items-center gap-2 mb-2">
          <Plug size={16} style={{ color: 'hsl(var(--primary))' }} />
          <span className="font-semibold text-sm">How it works</span>
        </div>
        <ul className="flex flex-col gap-1.5 text-sm" style={{ color: 'hsl(var(--muted-foreground))' }}>
          <li className="flex items-center gap-2">
            <CheckCircle2 size={14} style={{ color: 'hsl(var(--success))', flexShrink: 0 }} />
            DealerCenter sends a login MFA code to the Gmail inbox connected above.
          </li>
          <li className="flex items-center gap-2">
            <CheckCircle2 size={14} style={{ color: 'hsl(var(--success))', flexShrink: 0 }} />
            Relay reads that code automatically — no one has to copy/paste it in.
          </li>
          <li className="flex items-center gap-2">
            <CheckCircle2 size={14} style={{ color: 'hsl(var(--success))', flexShrink: 0 }} />
            Any system with a webhook key can POST an invoice to the URL above to queue it.
          </li>
        </ul>
      </Card>
      </>
      )}
    </>
  );
}

interface IntegrationTileProps {
  icon: React.ReactNode;
  name: string;
  connected: boolean;
  statusLine: string;
  expanded: boolean;
  onToggle: () => void;
  children: React.ReactNode;
}

function IntegrationTile({ icon, name, connected, statusLine, expanded, onToggle, children }: IntegrationTileProps) {
  return (
    <div
      className="p-4 rounded"
      style={{ border: '1px solid hsl(var(--border))', background: 'hsl(var(--card))' }}
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <div
            className="flex items-center justify-center rounded"
            style={{ width: '2rem', height: '2rem', background: 'hsl(var(--secondary))' }}
          >
            {icon}
          </div>
          <div>
            <div className="font-medium text-sm flex items-center gap-1.5">
              {name}
              {connected && <CheckCircle2 size={14} style={{ color: 'hsl(var(--success))' }} />}
            </div>
            <div className="text-xs" style={{ color: 'hsl(var(--muted-foreground))' }}>
              {statusLine}
            </div>
          </div>
        </div>
        <Button variant="outline" size="sm" onClick={onToggle}>
          {expanded ? 'Close' : 'Manage'}
        </Button>
      </div>
      {expanded && (
        <div className="mt-3 pt-3" style={{ borderTop: '1px solid hsl(var(--border))' }}>
          {children}
        </div>
      )}
    </div>
  );
}

export default function IntegrationsPage() {
  return <IntegrationsContent />;
}
