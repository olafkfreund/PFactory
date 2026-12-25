/**
 * A result for session A must never replace session B opened meanwhile (#1275).
 */
import { act, fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { usePlanStore } from '../../../stores/plan-store';
import { SessionDetail } from '../SessionDetail';
import type { PlanSession, SessionSummary } from '../../../shared/types/plan';

const session = (id: string, status = 'processed') => ({
  session_id: id,
  status,
  plan: { title: `Title ${id}`, description: '', criteria: [], target_kind: 'software', plan_type: 'feature' },
  review: null,
  epic: null,
  created_at: '2026-01-01T00:00:00Z',
}) as unknown as PlanSession;

const row = (id: string) => ({ session_id: id, status: 'processed' }) as unknown as SessionSummary;

const approvable = (id: string) => ({
  ...session(id),
  review: { gates_passed: true, threshold: 0.7, overall_score: 1, lenses: [] },
}) as unknown as PlanSession;

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

// GETs answer at once unless held; every POST waits for the test.
let held: Array<{ url: string; resolve: (r: Response) => void }>;
let holdGets: boolean;
const fetchFn = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
  const url = String(input);
  if ((init?.method ?? 'GET') === 'GET' && !holdGets) {
    const id = url.match(/sessions\/([^/?]+)/)?.[1];
    return Promise.resolve(json(id ? session(id) : { sessions: [row('A'), row('B')] }));
  }
  return new Promise<Response>((resolve) => held.push({ url, resolve }));
}) as unknown as typeof fetch;

const store = () => usePlanStore.getState();
const settle = (i: number, body: unknown, status = 200) => held[i].resolve(json(body, status));

const actions: Array<[string, () => Promise<unknown>]> = [
  ['process', () => store().processCurrentSession()],
  ['save', () => store().processCurrentSession({ title: 'x' })],
  ['apply suggestions', () => store().applyAcceptedSuggestions({ accepted: [] } as never)],
  ['approve', () => store().approveCurrentSession({ approver: 'me' })],
  ['reject', () => store().rejectCurrentSession({ approver: 'me', feedback: 'no' })],
  ['emit', () => store().emitCurrentSession({ repo: 'o/r', dry_run: true })],
];

beforeEach(async () => {
  held = [];
  holdGets = false;
  usePlanStore.setState({
    sessions: [row('A'), row('B')], currentSession: null, sessionLoading: false,
    actionBusy: null, actionError: null, actionErrorSessionId: null, error: null, fetchFn,
  });
  await store().selectSession('A');
});

describe.each(actions)('%s on A, then open B', (_name, start) => {
  it('keeps B and updates the row of A', async () => {
    const run = start();
    await store().selectSession('B');
    settle(0, session('A', 'approved'));
    await run;
    expect(store().currentSession?.session_id).toBe('B');
    expect(store().sessions[0].status).toBe('approved');
    expect(store().sessionLoading).toBe(false);
    expect(store().actionBusy).toBeNull();
  });

  it('does not report the error of A on B', async () => {
    const run = start().catch(() => {});
    await store().selectSession('B');
    settle(0, { detail: 'boom' }, 500);
    await run;
    expect(store().error).toBeNull();
    expect(store().actionError).toContain('boom');
    expect(store().sessionLoading).toBe(false);
    expect(store().actionBusy).toBeNull();
  });
});

describe('open session', () => {
  it('a load of A that returns after B was opened is dropped', async () => {
    holdGets = true;
    const a = store().selectSession('A');
    const b = store().selectSession('B');
    settle(1, session('B'));
    settle(0, session('A'));
    await Promise.all([a, b]);
    expect(store().currentSession?.session_id).toBe('B');
    expect(store().sessionLoading).toBe(false);
  });

  it('two actions on the same session leave no busy flag', async () => {
    const approve = store().approveCurrentSession({ approver: 'me' });
    const emit = store().emitCurrentSession({ repo: 'o/r', dry_run: true });
    settle(1, session('A', 'emitted'));
    settle(0, session('A', 'approved'));
    await Promise.all([approve, emit]);
    expect(store().sessionLoading).toBe(false);
  });

  it('a successful retry clears the error left by the failed action', async () => {
    const first = store().approveCurrentSession({ approver: 'me' }).catch(() => {});
    await store().selectSession('B');
    settle(0, { detail: 'boom' }, 500);
    await first;
    // The row is read again, and the board keeps the message.
    expect(String(vi.mocked(fetchFn).mock.calls.slice(-1)[0]?.[0])).toMatch(/sessions(\?|$)/);
    expect(store().actionError).toContain('boom');
    await store().selectSession('A');
    const retry = store().approveCurrentSession({ approver: 'me' });
    settle(1, session('A', 'approved'));
    await retry;
    expect(store().actionError).toBeNull();
    expect(store().actionErrorSessionId).toBeNull();
  });

  it('a late re-read of the failed plan A does not replace B', async () => {
    const run = store().emitCurrentSession({ repo: 'o/r', dry_run: true });
    holdGets = true;
    settle(0, { detail: 'boom' }, 500);
    await expect(run).rejects.toThrow('boom');
    expect(held[1]?.url).toContain('sessions/A'); // the re-read of A is now held
    holdGets = false;
    await store().selectSession('B');
    await act(async () => {
      settle(1, session('A', 'failed'));
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(store().currentSession?.session_id).toBe('B');
  });

  it('of two re-reads of A, the newer one wins', async () => {
    const first = store().emitCurrentSession({ repo: 'o/r', dry_run: true }).catch(() => {});
    const second = store().approveCurrentSession({ approver: 'me' }).catch(() => {});
    holdGets = true;
    settle(0, { detail: 'boom' }, 500);
    await first;
    settle(1, { detail: 'boom' }, 500);
    await second;
    const reads = held.filter((h) => h.url.endsWith('sessions/A'));
    expect(reads).toHaveLength(2);
    // The older read answers first; it must not keep the newer one out.
    await act(async () => {
      reads[0].resolve(json(session('A', 'ingested')));
      await new Promise((resolve) => setTimeout(resolve, 0));
      reads[1].resolve(json(session('A', 'failed')));
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(store().currentSession?.status).toBe('failed');
  });

  it('keeps the reason of another plan until that plan is acted on', async () => {
    const run = store().emitCurrentSession({ repo: 'o/r', dry_run: true });
    await store().selectSession('B');
    settle(0, { detail: 'boom' }, 500);
    await expect(run).rejects.toThrow('boom');
    expect(store().actionError).toContain('boom');
    // An action on another plan does not clear it.
    const other = store().emitCurrentSession({ repo: 'o/r', dry_run: true });
    settle(1, session('B', 'emitted'));
    await other;
    expect(store().actionError).toContain('boom');
  });

  it('a later action clears the reason of a refused new plan', async () => {
    const run = store().ingestTextPlan({ text: 'x' } as never);
    settle(0, { detail: 'boom' }, 500);
    await expect(run).rejects.toThrow('boom');
    expect(store().actionError).toContain('boom');
    expect(store().actionErrorSessionId).toBeNull();
    const next = store().approveCurrentSession({ approver: 'me' });
    settle(1, session('A', 'approved'));
    await next;
    expect(store().actionError).toBeNull();
  });

  it('a failure of the open session stays in its pane', async () => {
    const run = store().approveCurrentSession({ approver: 'me' });
    settle(0, { detail: 'boom' }, 500);
    await expect(run).rejects.toThrow('boom');
    expect(store().actionError).toContain('boom');
    expect(store().actionErrorSessionId).toBe('A');
    expect(store().error).toBeNull();
    expect(store().sessionLoading).toBe(false);
  });

  it('a failure of A while B is still loading is not kept as the error of B', async () => {
    const run = store().processCurrentSession();
    holdGets = true;
    const b = store().selectSession('B');
    settle(0, { detail: 'boom' }, 500);
    holdGets = false;
    await expect(run).rejects.toThrow('boom');
    settle(1, session('B'));
    await b;
    expect(store().error).toBeNull();
    expect(store().actionError).toContain('boom');
  });

  it('a load of A that fails after B was opened is dropped', async () => {
    holdGets = true;
    const a = store().selectSession('A');
    const b = store().selectSession('B');
    settle(0, { detail: 'boom' }, 500);
    await a;
    expect(store().error).toBeNull();
    expect(store().sessionLoading).toBe(true);
    settle(1, session('B'));
    await b;
    expect(store().currentSession?.session_id).toBe('B');
  });

  it('a load that returns after the pane was closed is dropped', async () => {
    holdGets = true;
    const a = store().selectSession('B');
    store().clearCurrentSession();
    settle(0, session('B'));
    await a;
    expect(store().currentSession).toBeNull();
    expect(store().sessionLoading).toBe(false);
  });

  it('a panel of A that finishes late does not reload B', async () => {
    holdGets = true;
    const view = render(<SessionDetail sessionId="A" onBack={() => {}} />);
    await act(async () => { settle(0, approvable('A')); });
    holdGets = false;
    fireEvent.mouseDown(screen.getByRole('tab', { name: 'Approval' }));
    fireEvent.change(screen.getByTestId('approver-input'), { target: { value: 'me' } });
    fireEvent.click(screen.getByTestId('approve-btn'));
    view.rerender(<SessionDetail sessionId="B" onBack={() => {}} />);
    await screen.findByText('Title B');
    act(() => { void store().emitCurrentSession({ repo: 'o/r', dry_run: false }); });
    const calls = vi.mocked(fetchFn).mock.calls.length;
    await act(async () => { settle(1, session('A', 'approved')); });
    expect(vi.mocked(fetchFn).mock.calls.length).toBe(calls);
    expect(store().sessionLoading).toBe(true);
  });

  it('the pane still shows B after A finishes processing', async () => {
    const view = render(<SessionDetail sessionId="A" onBack={() => {}} />);
    await screen.findByText('Title A');
    let run!: Promise<void>;
    act(() => { run = store().processCurrentSession(); });
    view.rerender(<SessionDetail sessionId="B" onBack={() => {}} />);
    await screen.findByText('Title B');
    // A save on B would be dropped while A is processing, so the button is off.
    expect(screen.getByTestId<HTMLButtonElement>('reprocess-btn').disabled).toBe(true);
    await act(async () => { settle(0, session('A')); await run; });
    expect(screen.getByText('Title B')).toBeTruthy();
  });

  it('the pane of B does not show the card-action error of A', async () => {
    const view = render(<SessionDetail sessionId="A" onBack={() => {}} />);
    await screen.findByText('Title A');
    let run!: Promise<void>;
    act(() => { run = store().actOnSession('A', 'process'); });
    view.rerender(<SessionDetail sessionId="B" onBack={() => {}} />);
    await screen.findByText('Title B');
    await act(async () => { settle(0, { detail: 'boom' }, 500); await run; });
    expect(screen.queryByRole('alert')).toBeNull();
    view.rerender(<SessionDetail sessionId="A" onBack={() => {}} />);
    await screen.findByText('Title A');
    expect(screen.getByRole('alert').textContent).toContain('boom');
  });
});
