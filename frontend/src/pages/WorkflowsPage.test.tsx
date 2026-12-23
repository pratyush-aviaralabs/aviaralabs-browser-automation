import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import WorkflowsPage from './WorkflowsPage';

type FetchCall = [string, RequestInit | undefined];

function jsonResponse(status: number, body: unknown) {
  return Promise.resolve({
    status,
    ok: status >= 200 && status < 300,
    json: () => Promise.resolve(body),
  });
}

const DEALERCENTER_WORKFLOW = {
  integration_type: 'dealercenter',
  workflow_key: 'costadd_pipeline',
  display_name: 'CostAddPipeline',
  is_active: true,
  steps: ['LoginTool', 'SearchInvoiceTool', 'CostAddTool', 'VerifyCostAddTool', 'FileUploadTool', 'VerifyFileUploadTool'],
  config: null,
};

const FLOWHUB_REC_WORKFLOW = {
  integration_type: 'flowhub',
  workflow_key: 'accounting_rec',
  display_name: 'Accounting (Rec)',
  is_active: true,
  steps: ['FlowhubLoginTool', 'FlowhubAccountingReportTool', 'FlowhubCategorySalesDownloadTool', 'WebhookDelivery'],
  config: { store_name: 'Strawberry Fields - DTC', webhook_url: 'https://hook.example.com/a', report_type: 'REC' },
};

function makeFetchMock(workflows: unknown[], onPut?: (body: unknown) => void) {
  return vi.fn((url: string, options?: RequestInit) => {
    const method = options?.method ?? 'GET';
    if (url === '/workflows' && method === 'GET') return jsonResponse(200, workflows);
    if (url === '/integrations/flowhub/workflows/accounting_rec' && method === 'PUT') {
      onPut?.(JSON.parse(options!.body as string));
      return jsonResponse(200, { workflow_key: 'accounting_rec' });
    }
    return jsonResponse(200, {});
  });
}

describe('WorkflowsPage', () => {
  beforeEach(() => {
    localStorage.setItem('auth_token', 'tok123');
  });

  afterEach(() => {
    localStorage.clear();
    vi.unstubAllGlobals();
  });

  it("lists both integrations' workflows with their steps", async () => {
    vi.stubGlobal('fetch', makeFetchMock([DEALERCENTER_WORKFLOW, FLOWHUB_REC_WORKFLOW]));
    const user = userEvent.setup();
    render(<WorkflowsPage />);

    const dcRow = await screen.findByText('CostAddPipeline');
    await user.click(dcRow);
    for (const step of DEALERCENTER_WORKFLOW.steps) {
      expect(await screen.findByText(step)).toBeInTheDocument();
    }

    const recRow = await screen.findByText('Accounting (Rec)');
    await user.click(recRow);
    for (const step of FLOWHUB_REC_WORKFLOW.steps) {
      expect(await screen.findByText(step)).toBeInTheDocument();
    }
    expect(screen.getByLabelText('Store Name')).toHaveValue('Strawberry Fields - DTC');
  });

  it('saving the flowhub config form PUTs the workflow and shows Saved', async () => {
    const puts: unknown[] = [];
    vi.stubGlobal('fetch', makeFetchMock([FLOWHUB_REC_WORKFLOW], (body) => puts.push(body)));
    const user = userEvent.setup();
    render(<WorkflowsPage />);

    await user.click(await screen.findByText('Accounting (Rec)'));
    const storeInput = await screen.findByLabelText('Store Name');
    await user.clear(storeInput);
    await user.type(storeInput, 'New Store');
    await user.click(screen.getByRole('button', { name: /save/i }));

    expect(await screen.findByText(/saved/i)).toBeInTheDocument();
    expect(puts).toEqual([{ store_name: 'New Store', webhook_url: 'https://hook.example.com/a', signing_secret: undefined }]);
  });

  it('the dealercenter detail view has no editable config form', async () => {
    vi.stubGlobal('fetch', makeFetchMock([DEALERCENTER_WORKFLOW]));
    const user = userEvent.setup();
    render(<WorkflowsPage />);

    await user.click(await screen.findByText('CostAddPipeline'));
    expect(screen.queryByLabelText('Store Name')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Webhook URL')).not.toBeInTheDocument();
  });
});
