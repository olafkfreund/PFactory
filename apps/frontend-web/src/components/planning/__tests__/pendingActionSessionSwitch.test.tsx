/**
 * A request still running for plan A keeps A busy after B was opened (#1286).
 */
import { act, fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { usePlanStore } from '../../../stores/plan-store';
import { SessionDetail } from '../SessionDetail';
import type { PlanSession } from '../../../shared/types/plan';

const session = (id: string) => ({
  session_id: id,
  status: 'processed',
  plan: { title: `Title ${id}`, description: '', criteria: [], target_kind: 'software', plan_type: 'feature' },
  review: { gates_passed: true, threshold: 0.7, overall_score: 1, lenses: [] },
  epic: null,
  created_at: '2026-01-01T00:00:00Z',
}) as unknown as PlanSession;

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

// GETs answer at once unless `holdGet` is set; every POST waits for the test.
let held: Array<(r: Response) => void>;
let holdGet = false;
const fetchFn = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
  if ((init?.method ?? 'GET') === 'GET') {
    const id = String(input).match(/sessions\/([^/?]+)/)?.[1];
    if (!holdGet) return Promise.resolve(json(id ? session(id) : { sessions: [] }));
  }
  return new Promise<Response>((resolve) => held.push(resolve));
}) as unknown as typeof fetch;

const store = () => usePlanStore.getState();

const actions: Array<[string, () => Promise<unknown>]> = [
  ['approve', () => store().approveCurrentSession({ approver: 'me' })],
  ['reject', () => store().rejectCurrentSession({ approver: 'me', feedback: 'no' })],
  ['emit', () => store().emitCurrentSession({ repo: 'o/r', dry_run: false })],
  ['apply suggestions', () => store().applyAcceptedSuggestions({ accepted: [] } as never)],
];

beforeEach(async () => {
  held = [];
  holdGet = false;
  usePlanStore.setState({
    sessions: [], currentSession: null, sessionLoading: false,
    actionBusy: null, actionError: null, actionErrorSessionId: null, error: null, fetchFn,
  });
  await store().selectSession('A');
});

describe.each(actions)('%s on A, open B, return to A', (_name, start) => {
  it.each([200, 500])('stays busy until the request answers %s', async (status) => {
    const run = start().catch(() => {});
    await store().selectSession('B');
    expect(store().sessionLoading).toBe(false);
    await store().selectSession('A');
    expect(store().sessionLoading).toBe(true);

    held[0](json(status === 200 ? session('A') : { detail: 'boom' }, status));
    await run;
    expect(store().sessionLoading).toBe(false);
    await store().selectSession('B');
    await store().selectSession('A');
    expect(store().sessionLoading).toBe(false);
  });
});

describe('the reopened plan', () => {
  it.each([200, 500])('shows its error when its first load fails, also after the answer %s', async (status) => {
    const run = store().approveCurrentSession({ approver: 'me' }).catch(() => {});
    await store().selectSession('B');
    holdGet = true;
    const load = store().selectSession('A');
    held[1](json({ detail: 'load failed' }, 500));
    await load;
    expect(store().sessionLoading).toBe(false);
    expect(store().error).toBeTruthy();

    held[0](json(status === 200 ? session('A') : { detail: 'boom' }, status));
    await run;
    expect(store().sessionLoading).toBe(false);
    expect(store().error).toBeTruthy();
  });

  it('stays busy when reloading the open plan fails', async () => {
    const run = store().approveCurrentSession({ approver: 'me' });
    holdGet = true;
    const load = store().refreshCurrentSession();
    held[1](json({ detail: 'load failed' }, 500));
    await load;
    expect(store().sessionLoading).toBe(true);

    held[0](json(session('A')));
    await run;
    expect(store().sessionLoading).toBe(false);
  });

  it('keeps the failure of the request a reload waited for', async () => {
    const run = store().rejectCurrentSession({ approver: 'me', feedback: 'no' }).catch(() => {});
    holdGet = true;
    const load = store().refreshCurrentSession();
    holdGet = false;
    held[0](json({ detail: 'boom' }, 500));
    await run;
    const failure = store().actionError;
    expect(failure).toBeTruthy();

    held[1](json(session('A')));
    await load;
    expect(store().actionError).toBe(failure);
    expect(store().sessionLoading).toBe(false);
  });

  it('is read again when the request answers while it loads', async () => {
    const run = store().approveCurrentSession({ approver: 'me' });
    await store().selectSession('B');
    holdGet = true;
    const load = store().selectSession('A');
    holdGet = false;
    held[0](json({ ...session('A'), status: 'approved' }));
    await run;
    held[1](json(session('A'))); // read before the approval was saved
    vi.mocked(fetchFn).mockImplementationOnce(async () => json({ ...session('A'), status: 'approved' }));
    await load;
    expect(store().currentSession?.status).toBe('approved');
    expect(store().sessionLoading).toBe(false);
  });

  it('drops the second read when another plan was opened during it', async () => {
    const run = store().approveCurrentSession({ approver: 'me' });
    await store().selectSession('B');
    holdGet = true;
    const load = store().selectSession('A');
    holdGet = false;
    held[0](json(session('A')));
    await run;
    let release: ((r: Response) => void) | undefined;
    vi.mocked(fetchFn).mockImplementationOnce(() => new Promise<Response>((r) => { release = r; }));
    held[1](json(session('A')));
    await vi.waitFor(() => expect(release).toBeDefined());
    await store().selectSession('B');
    release!(json(session('A')));
    await load;
    expect(store().currentSession?.session_id).toBe('B');
  });

  it('keeps Refresh disabled while approve runs', async () => {
    render(<SessionDetail sessionId="A" onBack={() => {}} />);
    let run!: Promise<unknown>;
    act(() => {
      run = store().approveCurrentSession({ approver: 'me' });
    });
    await act(() => store().selectSession('B'));
    await act(() => store().selectSession('A'));
    expect(screen.getByRole('button', { name: 'Refresh session' })).toBeDisabled();

    await act(async () => {
      held[0](json(session('A')));
      await run;
    });
    expect(screen.getByRole('button', { name: 'Refresh session' })).toBeEnabled();
  });

  it('keeps a refused reject on screen', async () => {
    render(<SessionDetail sessionId="A" onBack={() => {}} />);
    fireEvent.mouseDown(await screen.findByRole('tab', { name: 'Approval' }), { button: 0 });
    fireEvent.change(screen.getByTestId('approver-input'), { target: { value: 'me' } });
    fireEvent.click(screen.getByTestId('reject-toggle-btn'));
    fireEvent.change(screen.getByTestId('reject-feedback-input'), { target: { value: 'no' } });
    fireEvent.click(screen.getByTestId('reject-confirm-btn'));

    await act(async () => {
      held[0](json({ detail: 'this plan is already rejected by bob' }, 409));
    });
    expect(screen.getAllByText(/already rejected by bob/).length).toBeGreaterThan(0);
  });
});
