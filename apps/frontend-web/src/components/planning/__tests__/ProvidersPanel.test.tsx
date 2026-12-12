/**
 * @vitest-environment jsdom
 *
 * Tests for <ProvidersPanel>:
 *  - renders the three source states ("On", "Off for this project",
 *    "Not enabled in this deployment")
 *  - admin sees toggles only on deployment-enabled sources, saves via PATCH
 *    with disabledPlanSources, and refetches the scoped GET after save
 *  - read-only viewer (can_edit: false) sees states with no toggles or Save
 *  - changing projectId refetches with the new project_id
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import '@testing-library/jest-dom/vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '../../../shared/i18n';
import { ProvidersPanel } from '../ProvidersPanel';
import type { AdaptersResponse } from '../../../lib/planning-api';

interface RecordedCall {
  url: string;
  method: string;
  body?: unknown;
}

function makeJsonResponse(body: unknown, opts: { ok?: boolean; status?: number; statusText?: string } = {}): Response {
  const { ok = true, status = 200, statusText = 'OK' } = opts;
  return {
    ok,
    status,
    statusText,
    json: () => Promise.resolve(body),
    text: () => Promise.resolve(JSON.stringify(body)),
  } as Response;
}

function createMockFetch(handler: (call: RecordedCall) => Response): {
  fetchFn: typeof fetch;
  calls: RecordedCall[];
} {
  const calls: RecordedCall[] = [];
  const fetchFn: typeof fetch = (input, init) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
    const method = init?.method ?? 'GET';
    const body = typeof init?.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined;
    const call: RecordedCall = { url, method, body };
    calls.push(call);
    return Promise.resolve(handler(call));
  };
  return { fetchFn, calls };
}

beforeEach(() => {
  localStorage.setItem('pfactory-token', 'test-token-providers');
});

describe('<ProvidersPanel>', () => {
  it.each([
    { scenario: 'current', adapters: ['kubernetes'], connectors: [] },
    { scenario: 'stale', adapters: ['kubernetes', 'gcp'], connectors: ['confluence'] },
  ])('saves only deployment-enabled sources and refetches with $scenario disabled lists', async ({ adapters, connectors }) => {
    let adaptersPayload: AdaptersResponse = {
      infra_adapters: ['aws', 'kubernetes', 'gcp'],
      knowledge_connectors: ['best-practices', 'confluence'],
      enabled: {
        adapters: ['aws', 'kubernetes'],
        connectors: ['best-practices'],
      },
      disabled: { adapters, connectors },
      can_edit: true,
    };

    const { fetchFn, calls } = createMockFetch((call) => {
      if (call.url === '/api/plan/meta/providers') {
        return makeJsonResponse({ providers: ['anthropic'] });
      }
      if (call.url === '/api/plan/meta/adapters?project_id=proj-a' && call.method === 'GET') {
        return makeJsonResponse(adaptersPayload);
      }
      if (call.url === '/api/projects/proj-a/settings' && call.method === 'PATCH') {
        const body = call.body as {
          disabledPlanSources: { adapters: string[]; connectors: string[] };
        };
        adaptersPayload = {
          ...adaptersPayload,
          disabled: body.disabledPlanSources,
        };
        return makeJsonResponse({ success: true, message: 'Settings updated' });
      }
      return makeJsonResponse({ detail: `Unexpected ${call.method} ${call.url}` }, { ok: false, status: 404, statusText: 'Not Found' });
    });

    render(<ProvidersPanel projectId="proj-a" fetchFn={fetchFn} />);

    await screen.findByTestId('providers-panel');

    // Three states across adapters and connectors
    const awsRow = screen.getByTestId('source-row-adapter-aws');
    expect(within(awsRow).getByText('On')).toBeInTheDocument();
    expect(within(awsRow).getByRole('switch')).toHaveAttribute('aria-checked', 'true');

    const k8sRow = screen.getByTestId('source-row-adapter-kubernetes');
    expect(within(k8sRow).getByText('Off for this project')).toBeInTheDocument();
    expect(within(k8sRow).getByRole('switch')).toHaveAttribute('aria-checked', 'false');

    const gcpRow = screen.getByTestId('source-row-adapter-gcp');
    expect(within(gcpRow).getByText('Not enabled in this deployment')).toBeInTheDocument();
    expect(within(gcpRow).queryByRole('switch')).not.toBeInTheDocument();

    const bpRow = screen.getByTestId('source-row-connector-best-practices');
    expect(within(bpRow).getByText('On')).toBeInTheDocument();
    expect(within(bpRow).getByRole('switch')).toHaveAttribute('aria-checked', 'true');

    const confRow = screen.getByTestId('source-row-connector-confluence');
    expect(within(confRow).getByText('Not enabled in this deployment')).toBeInTheDocument();
    expect(within(confRow).queryByRole('switch')).not.toBeInTheDocument();

    // Note that changes apply from the next processing
    expect(screen.getByText(/next processing/i)).toBeInTheDocument();

    // Save is disabled before any toggle
    const saveButton = screen.getByRole('button', { name: 'Save' });
    expect(saveButton).toBeDisabled();

    // Turn aws OFF, turn kubernetes ON, turn best-practices OFF
    fireEvent.click(within(awsRow).getByRole('switch'));
    fireEvent.click(within(k8sRow).getByRole('switch'));
    fireEvent.click(within(bpRow).getByRole('switch'));

    expect(within(awsRow).getByText('Off for this project')).toBeInTheDocument();
    expect(within(k8sRow).getByText('On')).toBeInTheDocument();
    expect(within(bpRow).getByText('Off for this project')).toBeInTheDocument();
    expect(saveButton).toBeEnabled();

    fireEvent.click(saveButton);

    await waitFor(() => {
      expect(screen.getByText('Saved')).toBeInTheDocument();
    });

    // Verify PATCH payload
    const patchCalls = calls.filter((c) => c.method === 'PATCH');
    expect(patchCalls).toHaveLength(1);
    expect(patchCalls[0].url).toBe('/api/projects/proj-a/settings');
    expect(patchCalls[0].body).toEqual({
      disabledPlanSources: {
        adapters: ['aws'],
        connectors: ['best-practices'],
      },
    });

    // Verify scoped GET was called initially AND refetched after PATCH
    const scopedGets = calls.filter(
      (c) => c.method === 'GET' && c.url === '/api/plan/meta/adapters?project_id=proj-a',
    );
    expect(scopedGets).toHaveLength(2);
    const patchIdx = calls.findIndex((c) => c.method === 'PATCH');
    const getIndices = calls
      .map((c, idx) =>
        c.method === 'GET' && c.url === '/api/plan/meta/adapters?project_id=proj-a' ? idx : -1,
      )
      .filter((idx) => idx >= 0);
    expect(getIndices[getIndices.length - 1]).toBeGreaterThan(patchIdx);
  });

  it('renders read-only without toggles or Save button when can_edit is false', async () => {
    const { fetchFn } = createMockFetch((call) => {
      if (call.url === '/api/plan/meta/providers') {
        return makeJsonResponse({ providers: ['anthropic'] });
      }
      if (call.url === '/api/plan/meta/adapters?project_id=proj-ro') {
        return makeJsonResponse({
          infra_adapters: ['aws', 'kubernetes', 'gcp'],
          knowledge_connectors: ['best-practices'],
          enabled: { adapters: ['aws', 'kubernetes'], connectors: ['best-practices'] },
          disabled: { adapters: ['kubernetes'], connectors: [] },
          can_edit: false,
        } satisfies AdaptersResponse);
      }
      return makeJsonResponse({}, { ok: false, status: 404, statusText: 'Not Found' });
    });

    render(<ProvidersPanel projectId="proj-ro" fetchFn={fetchFn} />);

    await screen.findByTestId('providers-panel');

    expect(within(screen.getByTestId('source-row-adapter-aws')).getByText('On')).toBeInTheDocument();
    expect(
      within(screen.getByTestId('source-row-adapter-kubernetes')).getByText('Off for this project'),
    ).toBeInTheDocument();
    expect(
      within(screen.getByTestId('source-row-adapter-gcp')).getByText('Not enabled in this deployment'),
    ).toBeInTheDocument();

    expect(screen.queryAllByRole('switch')).toHaveLength(0);
    expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument();
    expect(screen.queryByText(/next processing/i)).not.toBeInTheDocument();
  });

  it('refetches when projectId changes', async () => {
    const payloads: Record<string, AdaptersResponse> = {
      'proj-1': {
        infra_adapters: ['aws', 'kubernetes'],
        knowledge_connectors: ['best-practices'],
        enabled: { adapters: ['aws', 'kubernetes'], connectors: ['best-practices'] },
        disabled: { adapters: ['kubernetes'], connectors: [] },
        can_edit: true,
      },
      'proj-2': {
        infra_adapters: ['aws', 'kubernetes'],
        knowledge_connectors: ['best-practices'],
        enabled: { adapters: ['aws', 'kubernetes'], connectors: ['best-practices'] },
        disabled: { adapters: ['aws'], connectors: ['best-practices'] },
        can_edit: false,
      },
    };

    const { fetchFn, calls } = createMockFetch((call) => {
      if (call.url === '/api/plan/meta/providers') {
        return makeJsonResponse({ providers: ['anthropic'] });
      }
      const match = /\/api\/plan\/meta\/adapters\?project_id=(.+)$/.exec(call.url);
      if (match && match[1] in payloads) {
        return makeJsonResponse(payloads[match[1]]);
      }
      return makeJsonResponse({}, { ok: false, status: 404, statusText: 'Not Found' });
    });

    const { rerender } = render(<ProvidersPanel projectId="proj-1" fetchFn={fetchFn} />);

    await screen.findByTestId('providers-panel');
    expect(
      within(screen.getByTestId('source-row-adapter-kubernetes')).getByText('Off for this project'),
    ).toBeInTheDocument();
    expect(screen.getAllByRole('switch').length).toBeGreaterThan(0);

    rerender(<ProvidersPanel projectId="proj-2" fetchFn={fetchFn} />);

    await waitFor(() => {
      expect(
        within(screen.getByTestId('source-row-adapter-aws')).getByText('Off for this project'),
      ).toBeInTheDocument();
    });

    expect(
      within(screen.getByTestId('source-row-adapter-kubernetes')).getByText('On'),
    ).toBeInTheDocument();
    expect(
      within(screen.getByTestId('source-row-connector-best-practices')).getByText(
        'Off for this project',
      ),
    ).toBeInTheDocument();
    expect(screen.queryAllByRole('switch')).toHaveLength(0);

    expect(calls.some((c) => c.url === '/api/plan/meta/adapters?project_id=proj-1')).toBe(true);
    expect(calls.some((c) => c.url === '/api/plan/meta/adapters?project_id=proj-2')).toBe(true);
  });

  it('surfaces save errors without losing current edits', async () => {
    const spy = vi.fn();
    const { fetchFn } = createMockFetch((call) => {
      if (call.url === '/api/plan/meta/providers') {
        return makeJsonResponse({ providers: [] });
      }
      if (call.url === '/api/plan/meta/adapters?project_id=proj-err') {
        return makeJsonResponse({
          infra_adapters: ['aws'],
          knowledge_connectors: [],
          enabled: { adapters: ['aws'], connectors: [] },
          disabled: { adapters: [], connectors: [] },
          can_edit: true,
        } satisfies AdaptersResponse);
      }
      if (call.url === '/api/projects/proj-err/settings' && call.method === 'PATCH') {
        spy();
        return makeJsonResponse(
          { detail: 'Admin access required' },
          { ok: false, status: 403, statusText: 'Forbidden' },
        );
      }
      return makeJsonResponse({}, { ok: false, status: 404, statusText: 'Not Found' });
    });

    render(<ProvidersPanel projectId="proj-err" fetchFn={fetchFn} />);
    await screen.findByTestId('providers-panel');

    const awsRow = screen.getByTestId('source-row-adapter-aws');
    fireEvent.click(within(awsRow).getByRole('switch'));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('Admin access required');
    });
    expect(spy).toHaveBeenCalledTimes(1);
    expect(within(awsRow).getByText('Off for this project')).toBeInTheDocument();
  });
});
