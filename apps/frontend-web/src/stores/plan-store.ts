/**
 * Zustand store for the Planning Portal.
 *
 * Manages:
 *  - sessions list (SessionSummary[])
 *  - currently selected/active session (PlanSession | null)
 *  - loading and error state
 *  - actions that call planning-api.ts
 *
 * Injectable fetchFn threaded through all API calls for testability.
 */

import { create } from 'zustand';
import type { PlanSession, SessionSummary } from '../shared/types/plan';
import {
  listSessions,
  getSession,
  ingestText,
  ingestFile,
  processSession,
  updateAndProcess,
  waiveChecks,
  applySuggestions,
  type ApplySuggestionsRequest,
  type UpdateAndProcessRequest,
  type WaiveChecksRequest,
  approveSession,
  rejectSession,
  emitSession,
  discardSession,
  type FetchOptions,
  type IngestTextRequest,
  type ApproveRequest,
  type RejectRequest,
  type EmitRequest,
} from '../lib/planning-api';

// ── State interface ────────────────────────────────────────────────────

interface PlanState {
  // Data
  sessions: SessionSummary[];
  currentSession: PlanSession | null;

  // UI state
  loading: boolean;
  sessionsLoaded: boolean;
  sessionLoading: boolean;
  actionBusy: string | null;
  actionError: string | null;
  /** Session that `actionError` belongs to, so another session's pane hides it. */
  actionErrorSessionId: string | null;
  error: string | null;

  // Injectable fetch for testing
  fetchFn?: typeof fetch;

  // Actions
  setFetchFn: (fn: typeof fetch) => void;
  loadSessions: () => Promise<void>;
  refreshSessions: () => Promise<void>;
  selectSession: (sessionId: string) => Promise<void>;
  clearCurrentSession: () => void;
  ingestTextPlan: (body: IngestTextRequest) => Promise<PlanSession>;
  ingestFilePlan: (
    file: File,
    title?: string,
    category?: string,
    template?: string,
  ) => Promise<PlanSession>;
  /** Re-run the pipeline, optionally applying human edits first (#692). */
  processCurrentSession: (updates?: UpdateAndProcessRequest) => Promise<void>;
  /** Apply accepted suggestions and re-run the pipeline (#701). */
  applyAcceptedSuggestions: (body: ApplySuggestionsRequest) => Promise<void>;
  approveCurrentSession: (body: ApproveRequest) => Promise<void>;
  rejectCurrentSession: (body: RejectRequest) => Promise<void>;
  emitCurrentSession: (body: EmitRequest) => Promise<void>;
  refreshCurrentSession: () => Promise<void>;
  waiveSessionChecks: (sessionId: string, body: WaiveChecksRequest) => Promise<PlanSession>;
  actOnSession: (sessionId: string, action: 'process' | 'rerun' | 'dismiss') => Promise<void>;
  clearError: () => void;
}

// ── Store ──────────────────────────────────────────────────────────────

export const usePlanStore = create<PlanState>((set, get) => {
  // Only the latest session load may write; an older one is dropped (#1275).
  let loadSeq = 0;

  // Sessions with a request still running; reopening one shows it as busy (#1286).
  const pending = new Set<string>();

  // An action's result takes the pane only while its session is still open.
  const applyResult = (updated: PlanSession, row: Partial<SessionSummary>) => {
    pending.delete(updated.session_id);
    set((state) => ({
      ...(state.currentSession?.session_id === updated.session_id
        ? { currentSession: updated, sessionLoading: false }
        : {}),
      sessions: state.sessions.map((s) =>
        s.session_id === updated.session_id ? { ...s, ...row } : s,
      ),
    }));
  };

  // A new action replaces the message an earlier failed one left for this session,
  // or one that has no session (a refused new plan). Another session's stays (#1286).
  const clearedReason = (sessionId: string): Partial<PlanState> => {
    const owner = get().actionErrorSessionId;
    return owner === sessionId || owner === null ? { actionError: null, actionErrorSessionId: null } : {};
  };

  const startState = (sessionId: string): Partial<PlanState> => {
    pending.add(sessionId);
    return {
      sessionLoading: true,
      error: null,
      ...clearedReason(sessionId),
    };
  };

  // After a refusal, read the open plan again (the server may have changed it first).
  // Only the newest load writes, and a failed read is ignored: the reason is on the page.
  const reread = (sessionId: string) => {
    const shown = get().currentSession;
    if (shown?.session_id !== sessionId) return;
    const seq = ++loadSeq;
    const latest = () => seq === loadSeq && get().currentSession === shown;
    void getSession(sessionId, { fetchFn: get().fetchFn })
      .then((session) => {
        if (latest()) set({ currentSession: session, sessionLoading: pending.has(sessionId) });
      })
      .catch(() => {
        if (latest()) set({ sessionLoading: pending.has(sessionId) });
      });
  };

  // The reason goes to `actionError`, not `error`: it survives the plan being
  // closed, or remounted when its card changes column (#1295).
  const refused = (sessionId: string, err: unknown) => {
    set({
      actionError: err instanceof Error ? err.message : String(err),
      actionErrorSessionId: sessionId,
    });
    reread(sessionId);
    void get().refreshSessions();
  };

  const applyFailure = (sessionId: string, err: unknown) => {
    pending.delete(sessionId);
    if (get().currentSession?.session_id === sessionId) set({ sessionLoading: false });
    refused(sessionId, err);
  };

  // An ingest refusal has no session; it must not blank the board with `error`.
  const ingestStart = (): Partial<PlanState> => ({
    loading: true,
    error: null,
    ...(get().actionErrorSessionId === null ? { actionError: null } : {}),
  });

  const ingestRefused = (err: unknown) => {
    set({
      loading: false,
      actionError: err instanceof Error ? err.message : String(err),
      actionErrorSessionId: null,
    });
  };

  const processedRow = (updated: PlanSession): Partial<SessionSummary> => ({
    status: updated.status,
    gates_passed: updated.review?.gates_passed ?? null,
    ...(updated.epic ? { children: updated.epic.children.length } : {}),
  });

  return {
  sessions: [],
  currentSession: null,
  loading: false,
  sessionsLoaded: false,
  sessionLoading: false,
  actionBusy: null,
  actionError: null,
  actionErrorSessionId: null,
  error: null,
  fetchFn: undefined,

  setFetchFn(fn) {
    set({ fetchFn: fn });
  },

  clearError() {
    set({ error: null });
  },

  async loadSessions() {
    const opts: FetchOptions = { fetchFn: get().fetchFn };
    set({ loading: true, error: null });
    try {
      const result = await listSessions(opts);
      set({ sessions: result.sessions, loading: false, sessionsLoaded: true });
    } catch (err) {
      set({
        loading: false,
        error: err instanceof Error ? err.message : String(err),
      });
    }
  },

  // Quiet background refresh — does NOT toggle `loading` (so the auto-refresh
  // poll + WS reconnect/visibility self-heal never flash a spinner) and keeps
  // the last-good list on a transient error rather than blanking the board.
  async refreshSessions() {
    const opts: FetchOptions = { fetchFn: get().fetchFn };
    try {
      const result = await listSessions(opts);
      set({ sessions: result.sessions });
    } catch {
      // Swallow: a momentary blip shouldn't clear what the user is looking at.
    }
  },

  async actOnSession(sessionId, action) {
    if (get().actionBusy) return;
    const opts: FetchOptions = { fetchFn: get().fetchFn };
    set({ actionBusy: sessionId, actionError: null, actionErrorSessionId: null });
    try {
      if (action === 'dismiss') {
        const latest = await getSession(sessionId, opts);
        if (latest.status !== 'failed' && latest.status !== 'rejected' && latest.review?.gates_passed !== false) {
          throw new Error('dismissUnavailable');
        }
        await discardSession(sessionId, { actor: 'operator', reason: 'dismissed from board' }, opts);
      } else {
        const updated = await processSession(sessionId, opts);
        set((state) => ({
          currentSession: state.currentSession?.session_id === sessionId ? updated : state.currentSession,
          sessions: state.sessions.map((s) => s.session_id === sessionId ? {
            ...s,
            status: updated.status,
            board_state: updated.board_state,
            gates_passed: updated.review?.gates_passed ?? null,
            children: updated.epic?.children?.length ?? s.children,
          } : s),
        }));
      }
      await get().refreshSessions();
    } catch (err) {
      set({
        actionError: err instanceof Error ? err.message : String(err),
        actionErrorSessionId: sessionId,
      });
      reread(sessionId);
      await get().refreshSessions();
    } finally {
      set({ actionBusy: null });
    }
  },

  async selectSession(sessionId) {
    const opts: FetchOptions = { fetchFn: get().fetchFn };
    const seq = ++loadSeq;
    // Drop another session at once, so its pending actions no longer count as open.
    set((state) => ({
      currentSession:
        state.currentSession?.session_id === sessionId ? state.currentSession : null,
      sessionLoading: true,
      error: null,
    }));
    const wasPending = pending.has(sessionId);
    try {
      let session = await getSession(sessionId, opts);
      // The request answered during this load, so the record may be older than it (#1286).
      // Read again here: calling selectSession would clear that request's error.
      if (wasPending && !pending.has(sessionId)) session = await getSession(sessionId, opts);
      if (seq !== loadSeq) return;
      set({ currentSession: session, sessionLoading: pending.has(sessionId) });
    } catch (err) {
      if (seq !== loadSeq) return;
      set({
        // A plan that never loaded shows its error; it has no buttons to disable.
        sessionLoading: get().currentSession !== null && pending.has(sessionId),
        error: err instanceof Error ? err.message : String(err),
      });
    }
  },

  clearCurrentSession() {
    loadSeq++;
    set({ currentSession: null, sessionLoading: false, error: null });
  },

  async ingestTextPlan(body) {
    const opts: FetchOptions = { fetchFn: get().fetchFn };
    set(ingestStart());
    try {
      const session = await ingestText(body, opts);
      // Add a summary entry to the sessions list immediately
      set((state) => ({
        loading: false,
        currentSession: session,
        sessions: [
          {
            session_id: session.session_id,
            title: session.plan.title,
            status: session.status,
            target_kind: session.plan.target_kind,
            plan_type: session.plan.plan_type,
            children: 0,
            gates_passed: null,
            created_at: session.created_at,
          },
          ...state.sessions,
        ],
      }));
      return session;
    } catch (err) {
      ingestRefused(err);
      throw err;
    }
  },

  async ingestFilePlan(file, title, category, template) {
    const { fetchFn } = get();
    set(ingestStart());
    try {
      const session = await ingestFile(file, { title, category, template, fetchFn });
      set((state) => ({
        loading: false,
        currentSession: session,
        sessions: [
          {
            session_id: session.session_id,
            title: session.plan.title,
            status: session.status,
            target_kind: session.plan.target_kind,
            plan_type: session.plan.plan_type,
            children: 0,
            gates_passed: null,
            created_at: session.created_at,
          },
          ...state.sessions,
        ],
      }));
      return session;
    } catch (err) {
      ingestRefused(err);
      throw err;
    }
  },

  async applyAcceptedSuggestions(body: ApplySuggestionsRequest) {
    const { currentSession, fetchFn } = get();
    if (!currentSession) return;
    set(startState(currentSession.session_id));
    try {
      const updated = await applySuggestions(currentSession.session_id, body, { fetchFn });
      applyResult(updated, processedRow(updated));
    } catch (err) {
      applyFailure(currentSession.session_id, err);
      throw err;
    }
  },

  async processCurrentSession(updates?: UpdateAndProcessRequest) {
    const { currentSession, fetchFn } = get();
    if (!currentSession || get().actionBusy) return;
    const opts: FetchOptions = { fetchFn };
    set({ ...startState(currentSession.session_id), actionBusy: currentSession.session_id });
    try {
      const updated = updates
        ? await updateAndProcess(currentSession.session_id, updates, opts)
        : await processSession(currentSession.session_id, opts);
      applyResult(updated, processedRow(updated));
    } catch (err) {
      applyFailure(currentSession.session_id, err);
      throw err;
    } finally {
      set({ actionBusy: null });
    }
  },

  async approveCurrentSession(body) {
    const { currentSession, fetchFn } = get();
    if (!currentSession) return;
    const opts: FetchOptions = { fetchFn };
    set(startState(currentSession.session_id));
    try {
      const updated = await approveSession(currentSession.session_id, body, opts);
      applyResult(updated, { status: updated.status });
    } catch (err) {
      applyFailure(currentSession.session_id, err);
      throw err;
    }
  },

  async rejectCurrentSession(body) {
    const { currentSession, fetchFn } = get();
    if (!currentSession) return;
    const opts: FetchOptions = { fetchFn };
    set(startState(currentSession.session_id));
    try {
      const updated = await rejectSession(currentSession.session_id, body, opts);
      applyResult(updated, { status: updated.status });
    } catch (err) {
      applyFailure(currentSession.session_id, err);
      throw err;
    }
  },

  async emitCurrentSession(body) {
    const { currentSession, fetchFn } = get();
    if (!currentSession) return;
    const opts: FetchOptions = { fetchFn };
    set(startState(currentSession.session_id));
    try {
      const updated = await emitSession(currentSession.session_id, body, opts);
      applyResult(updated, { status: updated.status });
    } catch (err) {
      applyFailure(currentSession.session_id, err);
      throw err;
    }
  },

  async waiveSessionChecks(sessionId, body) {
    set(clearedReason(sessionId));
    try {
      return await waiveChecks(sessionId, body, { fetchFn: get().fetchFn });
    } catch (err) {
      refused(sessionId, err);
      throw err;
    }
  },

  async refreshCurrentSession() {
    const { currentSession } = get();
    if (!currentSession) return;
    await get().selectSession(currentSession.session_id);
  },
  };
});
