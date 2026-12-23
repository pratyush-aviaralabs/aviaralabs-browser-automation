import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { authFetch } from '../lib/api';
import DataTable, { type Column } from '../components/ui/DataTable';
import InlineEditCell from '../components/ui/InlineEditCell';
import Button from '../components/ui/Button';
import Input from '../components/ui/Input';
import Select from '../components/ui/Select';
import Label from '../components/ui/Label';
import Card from '../components/ui/Card';

const DAY_NAMES = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

interface FlowhubSchedule {
  frequency_unit: string;
  time_of_day: string;
  timezone: string;
  next_run_at: string | null;
  is_active: boolean;
}

interface FlowhubWorkflow {
  workflow_key: string;
  display_name: string;
  schedule: FlowhubSchedule | null;
}

type FrequencyUnit = 'HOUR' | 'DAY' | 'WEEK' | 'MONTH';
type TargetStatus = 'READY_FOR_PROCESSING' | 'FAILED' | 'PROCESSED_BUT_NEED_TO_VALIDATE';

interface Occurrence {
  time_of_day: string;
  day_of_week?: number;
  day_of_month?: number;
}

interface Scheduler {
  id: number;
  name: string;
  frequency_unit: FrequencyUnit;
  target_status: string;
  failure_cutoff_hours?: number | null;
  occurrences: Occurrence[];
  next_run_at?: string | null;
  last_run_at?: string | null;
  is_active: boolean;
}

interface TimezoneOption {
  value: string;
  label: string;
}

interface OccurrenceRowState {
  id: number;
  timeOfDay: string;
  dayOfWeek: string;
  dayOfMonth: string;
}

function frequencySummary(scheduler: Scheduler): string {
  const n = scheduler.occurrences.length;
  const times = scheduler.occurrences.map((o) => {
    if (scheduler.frequency_unit === 'WEEK') return `${DAY_NAMES[o.day_of_week ?? 0]} ${o.time_of_day}`;
    if (scheduler.frequency_unit === 'MONTH') return `day ${o.day_of_month} ${o.time_of_day}`;
    if (scheduler.frequency_unit === 'HOUR') return `:${o.time_of_day.split(':')[1]}`;
    return o.time_of_day;
  });
  const label = { HOUR: 'Hourly', DAY: 'Daily', WEEK: 'Weekly', MONTH: 'Monthly' }[scheduler.frequency_unit];
  return `${label} (${n}×) — ${times.join(', ')}`;
}

function fmtDateTime(iso?: string | null): string {
  return iso ? new Date(`${iso}Z`).toLocaleString() : '—';
}

// Module-level counter for occurrence-row React keys — plain state (not a
// ref) since nothing here needs to persist across renders beyond giving
// each row a stable, unique key.
let nextOccurrenceRowId = 0;
function buildOccurrenceRow(): OccurrenceRowState {
  nextOccurrenceRowId += 1;
  return { id: nextOccurrenceRowId, timeOfDay: '', dayOfWeek: '0', dayOfMonth: '' };
}

// Ported from backend/dealercenter_agent/web/static/schedulers.html (form
// markup lines 48-98, table markup lines 101-118, behavior lines 124-349):
// same endpoints, same create/toggle/cutoff-edit/delete flow, same dynamic
// occurrence-row add/remove/visibility logic. Visibility of the WEEK-only
// day-of-week select and MONTH-only day-of-month input is now conditional
// rendering instead of a CSS 'hidden' class, same end result.
//
// collectOccurrences (used at submit time) reads the CURRENT frequencyUnit
// state, not any per-row captured value — exactly like the original's own
// function of the same name (lines 231-240), which is what keeps a row's
// leftover day_of_week/day_of_month (set while a different unit was
// selected) from leaking into the submit payload once the unit changes.
// See the plan's Review Focus item for this task.
export default function SchedulersPage() {
  const [mode, setMode] = useState<'dealercenter' | 'flowhub'>('dealercenter');

  const [flowhubWorkflows, setFlowhubWorkflows] = useState<FlowhubWorkflow[]>([]);
  const [flowhubLoading, setFlowhubLoading] = useState(true);
  const [flowhubDrafts, setFlowhubDrafts] = useState<Record<string, { timeOfDay: string; timezone: string }>>({});

  const loadFlowhubWorkflows = useCallback(async () => {
    setFlowhubLoading(true);
    const response = await authFetch('/integrations/flowhub/workflows');
    if (response.ok) {
      const data: FlowhubWorkflow[] = await response.json();
      setFlowhubWorkflows(data);
      setFlowhubDrafts((prev) => {
        const next = { ...prev };
        for (const w of data) {
          if (!next[w.workflow_key]) {
            next[w.workflow_key] = { timeOfDay: w.schedule?.time_of_day ?? '', timezone: w.schedule?.timezone ?? '' };
          }
        }
        return next;
      });
    }
    setFlowhubLoading(false);
  }, []);

  useEffect(() => {
    if (mode === 'flowhub') loadFlowhubWorkflows();
  }, [mode, loadFlowhubWorkflows]);

  const handleFlowhubScheduleSave = async (workflowKey: string) => {
    const draft = flowhubDrafts[workflowKey];
    await authFetch(`/integrations/flowhub/workflows/${workflowKey}/schedule`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ frequency_unit: 'DAY', time_of_day: draft.timeOfDay, timezone: draft.timezone }),
    });
    await loadFlowhubWorkflows();
  };

  const handleFlowhubPauseToggle = async (workflowKey: string, checked: boolean) => {
    await authFetch(`/integrations/flowhub/workflows/${workflowKey}/schedule`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ is_active: checked }),
    });
    await loadFlowhubWorkflows();
  };

  const flowhubColumns: Column<FlowhubWorkflow>[] = [
    { key: 'display_name', header: 'Workflow', render: (w) => <span className="font-medium">{w.display_name}</span> },
    {
      key: 'schedule',
      header: 'Time of day / Timezone',
      render: (w) =>
        w.schedule ? (
          <div className="flex items-center gap-2">
            <Input
              type="time"
              aria-label="Time of day"
              value={flowhubDrafts[w.workflow_key]?.timeOfDay ?? ''}
              onChange={(event) => setFlowhubDrafts((prev) => ({ ...prev, [w.workflow_key]: { ...prev[w.workflow_key], timeOfDay: event.target.value } }))}
            />
            <Input
              type="text"
              aria-label="Timezone"
              value={flowhubDrafts[w.workflow_key]?.timezone ?? ''}
              onChange={(event) => setFlowhubDrafts((prev) => ({ ...prev, [w.workflow_key]: { ...prev[w.workflow_key], timezone: event.target.value } }))}
            />
            <Button size="sm" onClick={() => handleFlowhubScheduleSave(w.workflow_key)}>
              Save
            </Button>
          </div>
        ) : (
          <span style={{ color: 'hsl(var(--muted-foreground))' }}>Unscheduled</span>
        ),
    },
    {
      key: 'is_active',
      header: 'Active',
      render: (w) =>
        w.schedule ? (
          <input
            type="checkbox"
            aria-label="Active"
            checked={w.schedule.is_active}
            onChange={(event) => handleFlowhubPauseToggle(w.workflow_key, event.target.checked)}
          />
        ) : (
          <span style={{ color: 'hsl(var(--muted-foreground))' }}>—</span>
        ),
    },
    {
      key: 'next_run_at',
      header: 'Next run',
      render: (w) => <span style={{ color: 'hsl(var(--muted-foreground))' }}>{fmtDateTime(w.schedule?.next_run_at)}</span>,
    },
  ];

  const [name, setName] = useState('');
  const [frequencyUnit, setFrequencyUnit] = useState<FrequencyUnit>('DAY');
  const [targetStatus, setTargetStatus] = useState<TargetStatus>('READY_FOR_PROCESSING');
  const [failureCutoffHours, setFailureCutoffHours] = useState('30');
  const [timezone, setTimezone] = useState('');
  const [timezoneOptions, setTimezoneOptions] = useState<TimezoneOption[]>([]);
  const [formError, setFormError] = useState<string | null>(null);

  const [occurrences, setOccurrences] = useState<OccurrenceRowState[]>(() => [buildOccurrenceRow()]);

  const [schedulers, setSchedulers] = useState<Scheduler[]>([]);
  const [loading, setLoading] = useState(true);

  const loadSchedulers = useCallback(async () => {
    const response = await authFetch('/schedulers');
    if (!response.ok) {
      setLoading(false);
      return;
    }
    const data = await response.json();
    setSchedulers(data.items ?? []);
    setLoading(false);
  }, []);

  useEffect(() => {
    loadSchedulers();
  }, [loadSchedulers]);

  // Populates the timezone dropdown from the backend's IANA-derived US
  // list, then auto-selects whatever the browser reports as the user's
  // own zone — adding it as an extra option first if it's not already in
  // the US list, so the default is always correct for whoever is filling
  // out the form.
  useEffect(() => {
    let cancelled = false;
    async function initTimezones() {
      const response = await authFetch('/timezones');
      if (!response.ok) return;
      const data = await response.json();
      let items: TimezoneOption[] = data.items ?? [];
      const detected = Intl.DateTimeFormat().resolvedOptions().timeZone;
      if (detected && !items.some((tz) => tz.value === detected)) {
        items = [{ value: detected, label: detected }, ...items];
      }
      if (cancelled) return;
      setTimezoneOptions(items);
      if (detected) setTimezone(detected);
    }
    initTimezones();
    return () => {
      cancelled = true;
    };
  }, []);

  const addOccurrence = () => setOccurrences((prev) => [...prev, buildOccurrenceRow()]);

  const removeOccurrence = (id: number) =>
    setOccurrences((prev) => (prev.length > 1 ? prev.filter((row) => row.id !== id) : prev));

  const updateOccurrence = (id: number, patch: Partial<OccurrenceRowState>) =>
    setOccurrences((prev) => prev.map((row) => (row.id === id ? { ...row, ...patch } : row)));

  const collectOccurrences = (): Occurrence[] =>
    occurrences.map((row) => {
      const occ: Occurrence = { time_of_day: row.timeOfDay };
      if (frequencyUnit === 'WEEK') occ.day_of_week = parseInt(row.dayOfWeek, 10);
      if (frequencyUnit === 'MONTH') occ.day_of_month = parseInt(row.dayOfMonth, 10);
      return occ;
    });

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setFormError(null);
    const payload: Record<string, unknown> = {
      name,
      frequency_unit: frequencyUnit,
      target_status: targetStatus,
      timezone: timezone || 'UTC',
      occurrences: collectOccurrences(),
    };
    if (targetStatus === 'FAILED' && failureCutoffHours) {
      payload.failure_cutoff_hours = parseInt(failureCutoffHours, 10);
    }
    const response = await authFetch('/schedulers', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      setFormError(body.detail || `HTTP ${response.status}`);
      return;
    }
    setName('');
    setFrequencyUnit('DAY');
    setTargetStatus('READY_FOR_PROCESSING');
    setFailureCutoffHours('30');
    setOccurrences([buildOccurrenceRow()]);
    const detected = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (detected && timezoneOptions.some((tz) => tz.value === detected)) {
      setTimezone(detected);
    }
    await loadSchedulers();
  };

  const handleToggleActive = async (scheduler: Scheduler, checked: boolean) => {
    await authFetch(`/schedulers/${scheduler.id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ is_active: checked }),
    });
    await loadSchedulers();
  };

  const handleCutoffSave = async (scheduler: Scheduler, value: string) => {
    const parsed = value ? parseInt(value, 10) : null;
    await authFetch(`/schedulers/${scheduler.id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ failure_cutoff_hours: parsed }),
    });
    await loadSchedulers();
  };

  const handleDelete = async (scheduler: Scheduler) => {
    await authFetch(`/schedulers/${scheduler.id}`, { method: 'DELETE' });
    await loadSchedulers();
  };

  const columns: Column<Scheduler>[] = [
    {
      key: 'name',
      header: 'Name',
      render: (s) => <span className="font-medium">{s.name}</span>,
    },
    {
      key: 'frequency',
      header: 'Frequency',
      render: (s) => <span style={{ color: 'hsl(var(--muted-foreground))' }}>{frequencySummary(s)}</span>,
    },
    {
      key: 'target_status',
      header: 'Target status',
      render: (s) => <span style={{ color: 'hsl(var(--muted-foreground))' }}>{s.target_status}</span>,
    },
    {
      key: 'failure_cutoff_hours',
      header: 'Failure cutoff (hrs)',
      render: (s) =>
        s.target_status === 'FAILED' ? (
          <InlineEditCell
            value={s.failure_cutoff_hours != null ? String(s.failure_cutoff_hours) : ''}
            onSave={(value) => handleCutoffSave(s, value)}
          />
        ) : (
          <span style={{ color: 'hsl(var(--muted-foreground))' }}>—</span>
        ),
    },
    {
      key: 'occurrences',
      header: 'Occurrences',
      render: (s) => <span style={{ color: 'hsl(var(--muted-foreground))' }}>{s.occurrences.length}</span>,
    },
    {
      key: 'next_run_at',
      header: 'Next run',
      render: (s) => <span style={{ color: 'hsl(var(--muted-foreground))' }}>{fmtDateTime(s.next_run_at)}</span>,
    },
    {
      key: 'last_run_at',
      header: 'Last run',
      render: (s) => <span style={{ color: 'hsl(var(--muted-foreground))' }}>{fmtDateTime(s.last_run_at)}</span>,
    },
    {
      key: 'is_active',
      header: 'Active',
      render: (s) => (
        <input
          type="checkbox"
          aria-label="Active"
          checked={s.is_active}
          onChange={(event) => handleToggleActive(s, event.target.checked)}
        />
      ),
    },
    {
      key: 'actions',
      header: '',
      render: (s) => (
        <Button variant="destructive" size="sm" onClick={() => handleDelete(s)}>
          Delete
        </Button>
      ),
    },
  ];

  return (
    <>
      <div>
        <div className="sc-page-title">Schedulers</div>
        <div className="sc-page-subtitle">
          Recurring rules that pick up invoices in a given status and queue them for a run.
        </div>
      </div>

      <div className="flex items-center gap-2">
        <Button variant={mode === 'dealercenter' ? 'primary' : 'outline'} size="sm" onClick={() => setMode('dealercenter')}>
          DealerCenter
        </Button>
        <Button variant={mode === 'flowhub' ? 'primary' : 'outline'} size="sm" onClick={() => setMode('flowhub')}>
          Flowhub
        </Button>
      </div>

      {mode === 'flowhub' && (
        <DataTable columns={flowhubColumns} rows={flowhubWorkflows} getRowKey={(w) => w.workflow_key} loading={flowhubLoading} />
      )}

      {mode === 'dealercenter' && (
      <>
      <Card className="p-4">
        <div className="sc-label mb-3">New scheduler</div>

        <form className="flex flex-col gap-3" onSubmit={handleSubmit}>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <div>
              <Label htmlFor="scheduler-name">Name</Label>
              <Input
                id="scheduler-name"
                name="name"
                type="text"
                required
                placeholder="e.g. Morning batch"
                className="w-full"
                value={name}
                onChange={(event) => setName(event.target.value)}
              />
            </div>
            <div>
              <Label htmlFor="frequency-unit">Frequency</Label>
              <Select
                id="frequency-unit"
                name="frequency_unit"
                className="w-full"
                value={frequencyUnit}
                onChange={(event) => setFrequencyUnit(event.target.value as FrequencyUnit)}
              >
                <option value="HOUR">Hourly</option>
                <option value="DAY">Daily</option>
                <option value="WEEK">Weekly</option>
                <option value="MONTH">Monthly</option>
              </Select>
            </div>
            <div>
              <Label htmlFor="target-status">Target status</Label>
              <Select
                id="target-status"
                name="target_status"
                className="w-full"
                value={targetStatus}
                onChange={(event) => setTargetStatus(event.target.value as TargetStatus)}
              >
                <option value="READY_FOR_PROCESSING">Ready for processing</option>
                <option value="FAILED">Failed</option>
                <option value="PROCESSED_BUT_NEED_TO_VALIDATE">Needs validation</option>
              </Select>
            </div>
            <div>
              <Label htmlFor="timezone-select">Timezone</Label>
              <Select
                id="timezone-select"
                name="timezone"
                className="w-full"
                value={timezone}
                onChange={(event) => setTimezone(event.target.value)}
              >
                {timezoneOptions.map((tz) => (
                  <option key={tz.value} value={tz.value}>
                    {tz.value === tz.label ? tz.label : `${tz.label} — ${tz.value}`}
                  </option>
                ))}
              </Select>
            </div>
            {targetStatus === 'FAILED' && (
              <div>
                <Label htmlFor="failure-cutoff-hours">Failure cutoff (hours)</Label>
                <Input
                  id="failure-cutoff-hours"
                  name="failure_cutoff_hours"
                  type="number"
                  min={1}
                  className="w-full"
                  value={failureCutoffHours}
                  onChange={(event) => setFailureCutoffHours(event.target.value)}
                />
              </div>
            )}
          </div>

          <div>
            <div className="flex items-center justify-between mb-1">
              <Label className="mb-0">
                Occurrences — how many times it fires (once/twice/thrice/...), and exactly when
              </Label>
              <Button type="button" variant="outline" size="sm" onClick={addOccurrence}>
                + Add occurrence
              </Button>
            </div>
            <div className="flex flex-col gap-2">
              {occurrences.map((row) => (
                <div className="flex items-center gap-2" key={row.id}>
                  <Input
                    type="time"
                    required
                    aria-label="Time of day"
                    className="time-of-day"
                    value={row.timeOfDay}
                    onChange={(event) => updateOccurrence(row.id, { timeOfDay: event.target.value })}
                  />
                  {frequencyUnit === 'WEEK' && (
                    <Select
                      aria-label="Day of week"
                      className="day-of-week"
                      value={row.dayOfWeek}
                      onChange={(event) => updateOccurrence(row.id, { dayOfWeek: event.target.value })}
                    >
                      {DAY_NAMES.map((dayLabel, index) => (
                        <option key={dayLabel} value={index}>
                          {dayLabel}
                        </option>
                      ))}
                    </Select>
                  )}
                  {frequencyUnit === 'MONTH' && (
                    <Input
                      type="number"
                      min={1}
                      max={31}
                      placeholder="Day of month (1-31)"
                      aria-label="Day of month (1-31)"
                      className="w-40 day-of-month"
                      value={row.dayOfMonth}
                      onChange={(event) => updateOccurrence(row.id, { dayOfMonth: event.target.value })}
                    />
                  )}
                  <Button type="button" variant="destructive" size="sm" onClick={() => removeOccurrence(row.id)}>
                    Remove
                  </Button>
                </div>
              ))}
            </div>
          </div>

          <div className="flex items-center gap-2">
            <Button type="submit">Create scheduler</Button>
            {formError && (
              <span className="text-xs" style={{ color: 'hsl(var(--destructive))' }}>
                {formError}
              </span>
            )}
          </div>
        </form>
      </Card>

      <DataTable columns={columns} rows={schedulers} getRowKey={(s) => s.id} loading={loading} />
      </>
      )}
    </>
  );
}
