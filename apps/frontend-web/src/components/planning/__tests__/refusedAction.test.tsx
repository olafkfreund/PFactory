/**
 * A refused request keeps the server's reason on the page and nothing looks saved (#1295).
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

import { usePlanStore } from '../../../stores/plan-store';
import { SessionDetail } from '../SessionDetail';
import { PlanningView } from '../PlanningView';
import { PlanUploadForm } from '../PlanUploadForm';
import type { PlanSession } from '../../../shared/types/plan';

const REASON = 'refused by the server';

const session = (status: string) => ({
  session_id: 's1',
  status,
  plan: { title: 'T', description: '', criteria: [], target_kind: 'software', plan_type: 'feature' },
  review: { gates_passed: true, threshold: 0.7, overall_score: 1, lenses: [] },
  annotation: {
    suggestions: [{ id: 'S1', mode: 'append_tag', replacement: 'r', suggestion: 's', severity: 'low' }],
    improved_markdown: '',
  },
  epic: null,
  created_at: '2026-01-01T00:00:00Z',
}) as unknown as PlanSession;

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

let status = 'approved';
const writes: string[] = [];
const fetchFn = vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
  const method = init?.method ?? 'GET';
  if (method === 'GET') return Promise.resolve(json(session(status)));
  writes.push(method);
  return Promise.resolve(json({ detail: REASON }, 409));
}) as unknown as typeof fetch;

beforeEach(() => {
  writes.length = 0;
  usePlanStore.setState({
    sessions: [], currentSession: null, loading: false, sessionLoading: false,
    actionBusy: null, actionError: null, actionErrorSessionId: null, error: null, fetchFn,
  });
});

async function open(sessionStatus: string, tab?: string) {
  status = sessionStatus;
  render(<SessionDetail sessionId="s1" onBack={() => {}} />);
  await screen.findByRole('tab', { name: 'Edit' });
  if (tab) fireEvent.mouseDown(screen.getByRole('tab', { name: tab }), { button: 0 });
}

const type = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

// Let the request, and any reload the panel starts after it, finish.
async function answered() {
  await waitFor(() => expect(writes).toHaveLength(1));
  await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
}

const reasonShown = () => expect(screen.queryAllByText(REASON).length).toBeGreaterThan(0);

describe('a refused request', () => {
  it('emit keeps the reason', async () => {
    await open('approved', 'Emit');
    fireEvent.change(screen.getByTestId('emit-repo-input'), { target: { value: 'o/r' } });
    fireEvent.click(screen.getByTestId('emit-btn'));
    await answered();
    reasonShown();
  });

  it.each(['approve', 'reject'])('%s keeps the reason', async (action) => {
    await open('processed', 'Approval');
    type(/approver/i, 'me');
    if (action === 'approve') {
      fireEvent.click(screen.getByTestId('approve-btn'));
    } else {
      fireEvent.click(screen.getByTestId('reject-toggle-btn'));
      fireEvent.change(screen.getByTestId('reject-feedback-input'), { target: { value: 'no' } });
      fireEvent.click(screen.getByTestId('reject-confirm-btn'));
    }
    await answered();
    reasonShown();
  });

  it('re-process keeps the reason and the edit stays unsaved', async () => {
    await open('processed');
    type('planEditor.title', 'New title');
    fireEvent.click(screen.getByTestId('reprocess-btn'));
    await answered();
    reasonShown();
    expect(screen.getByText('planEditor.unsavedChanges')).toBeInTheDocument();
  });

  it('the planning page keeps the open plan and the typed edit', async () => {
    const row = { session_id: 's1', title: 'T', status: 'processed', created_at: '2026-01-01T00:00:00Z' };
    const pageFetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
      !init?.method || init.method === 'GET'
        ? Promise.resolve(json((input as string).includes('s1') ? session('processed') : { sessions: [row] }))
        : fetchFn(input, init),
    ) as unknown as typeof fetch;
    usePlanStore.setState({ fetchFn: pageFetch });
    render(<PlanningView fetchFn={pageFetch} focusSessionId="s1" />);
    await screen.findByLabelText('planEditor.title');
    type('planEditor.title', 'New title');
    fireEvent.click(screen.getByTestId('reprocess-btn'));
    await answered();
    reasonShown();
    expect(screen.getByLabelText('planEditor.title')).toHaveValue('New title');
    expect(screen.getByText('planEditor.unsavedChanges')).toBeInTheDocument();
  });

  it.each(['after the refusal', 'while the request runs'])('closing the plan %s keeps the board', async (when) => {
    let refuse = () => {};
    const row = { session_id: 's1', title: 'T', status: 'processed', created_at: '2026-01-01T00:00:00Z' };
    const pageFetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      if (!init?.method || init.method === 'GET') {
        return Promise.resolve(json((input as string).includes('s1') ? session('processed') : { sessions: [row] }));
      }
      return new Promise<Response>((resolve) => {
        refuse = () => resolve(json({ detail: REASON }, 409));
      });
    }) as unknown as typeof fetch;
    usePlanStore.setState({ fetchFn: pageFetch });
    const view = render(<PlanningView fetchFn={pageFetch} focusSessionId="s1" />);
    await screen.findByLabelText('planEditor.title');
    // Without the deep link, which would open the plan again when the list is re-read.
    view.rerender(<PlanningView fetchFn={pageFetch} />);
    fireEvent.click(screen.getByTestId('reprocess-btn'));
    const close = () => fireEvent.click(screen.getByRole('button', { name: 'Back to sessions' }));
    if (when === 'while the request runs') close();
    await act(async () => {
      refuse();
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    if (when === 'after the refusal') close();
    expect(screen.queryByLabelText('planEditor.title')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /retry/i })).not.toBeInTheDocument();
    // With the plan closed the board shows the reason and names the plan.
    expect(screen.getByRole('alert')).toHaveTextContent(`T: ${REASON}`);
  });

  it('shows what the server saved before it refused', async () => {
    await open('processed');
    const saved = session('ingested');
    saved.plan.title = 'Saved title';
    saved.review = null;
    vi.mocked(fetchFn).mockImplementationOnce(() => {
      writes.push('POST');
      // From here on the server holds the saved edit.
      vi.mocked(fetchFn).mockImplementationOnce(() => Promise.resolve(json(saved)));
      return Promise.resolve(json({ detail: REASON }, 409));
    });
    type('planEditor.title', 'Saved title');
    fireEvent.click(screen.getByTestId('reprocess-btn'));
    await answered();
    reasonShown();
    expect(screen.getByText('planEditor.unsavedChanges')).toBeInTheDocument();
    expect(screen.queryByRole('tab', { name: 'Review' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'planEditor.discard' }));
    expect(screen.getByLabelText('planEditor.title')).toHaveValue('Saved title');
  });

  // The planning page with a server that lists one plan, in the state `server` holds.
  function page(focus: boolean, server = { status: 'processed', title: 'T' }, onPost?: () => void) {
    const pageFetch = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method && init.method !== 'GET') {
        onPost?.();
        writes.push(init.method);
        return Promise.resolve(json({ detail: REASON }, 409));
      }
      const plan = session(server.status);
      plan.plan.title = server.title;
      const row = { session_id: 's1', title: server.title, status: server.status, created_at: '2026-01-01T00:00:00Z' };
      return Promise.resolve(json((input as string).includes('s1') ? plan : { sessions: [row] }));
    }) as unknown as typeof fetch;
    usePlanStore.setState({ fetchFn: pageFetch, sessionsLoaded: false });
    render(<PlanningView fetchFn={pageFetch} focusSessionId={focus ? 's1' : undefined} />);
    return pageFetch;
  }

  function submitNewPlan() {
    fireEvent.click(screen.getByTestId('new-plan-btn'));
    fireEvent.click(screen.getByRole('button', { name: 'planUploadForm.pasteText' }));
    fireEvent.change(screen.getByTestId('plan-text-input'), { target: { value: 'x' } });
    fireEvent.click(screen.getByTestId('submit-btn'));
  }

  it('a refused new plan keeps its reason and the open plan', async () => {
    page(true);
    await screen.findByLabelText('planEditor.title');
    type('planEditor.title', 'New title');
    submitNewPlan();
    await answered();
    expect(within(screen.getByRole('dialog')).getByText(REASON)).toBeInTheDocument();
    expect(screen.getByLabelText('planEditor.title')).toHaveValue('New title');
  });

  it('a refused new plan leaves the board in place', async () => {
    page(false);
    await screen.findByTestId('plan-card');
    submitNewPlan();
    await answered();
    expect(within(screen.getByRole('dialog')).getByText(REASON)).toBeInTheDocument();
    expect(screen.getByTestId('plan-card')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /retry/i, hidden: true })).not.toBeInTheDocument();
  });

  it('keeps the reason when the saved edit moves the card to another column', async () => {
    const server = { status: 'processed', title: 'T' };
    page(true, server, () => Object.assign(server, { status: 'ingested', title: 'Saved title' }));
    await screen.findByLabelText('planEditor.title');
    type('planEditor.title', 'Saved title');
    fireEvent.click(screen.getByTestId('reprocess-btn'));
    await answered();
    await answered();
    reasonShown();
    // The board's row is re-read too, not only the open plan.
    expect(usePlanStore.getState().sessions[0]).toMatchObject({ status: 'ingested', title: 'Saved title' });
    expect(screen.getByLabelText('planEditor.title')).toHaveValue('Saved title');
  });

  it('a refused Process button re-reads the open plan', async () => {
    await open('processed');
    status = 'ingested';
    fireEvent.click(screen.getByTestId('process-btn'));
    await answered();
    reasonShown();
    expect(screen.getByText('ingested')).toBeInTheDocument();
  });

  it('a refused waiver re-reads the plan', async () => {
    const check = { check_id: 'c1', title: 'Hard check', status: 'fail', severity: 'high', hard: true, waivable: true, detail: '', remediation: '', evidence: {} };
    const withCheck = session('processed');
    withCheck.review!.readiness = { results: [check], waivers: [], generated_at: '2026-01-01T00:00:00Z' } as never;
    vi.mocked(fetchFn).mockImplementationOnce(() => Promise.resolve(json(withCheck)));
    await open('processed', 'Readiness');
    fireEvent.click(screen.getByText('Hard check'));
    fireEvent.click(screen.getByTestId('waive-btn-c1'));
    type('readiness.waive.reasonLabel', 'why');
    // Someone else discarded the plan.
    status = 'discarded';
    fireEvent.click(screen.getByTestId('waive-confirm-c1'));
    await answered();
    reasonShown();
    expect(screen.getByText('discarded')).toBeInTheDocument();
  });

  // Already correct; kept so that they stay so.
  it('apply suggestions keeps the reason', async () => {
    await open('processed', 'Suggestions');
    fireEvent.click(screen.getByTestId('accept-S1'));
    fireEvent.click(screen.getByTestId('apply-suggestions-btn'));
    await answered();
    reasonShown();
  });

  it('upload keeps the reason', async () => {
    const onSuccess = vi.fn();
    render(<PlanUploadForm fetchFn={fetchFn} onSuccess={onSuccess} />);
    fireEvent.click(screen.getByRole('button', { name: 'planUploadForm.pasteText' }));
    for (const box of screen.getAllByRole('textbox')) fireEvent.change(box, { target: { value: 'x' } });
    fireEvent.click(screen.getByTestId('submit-btn'));
    await answered();
    reasonShown();
    expect(onSuccess).not.toHaveBeenCalled();
  });
});
