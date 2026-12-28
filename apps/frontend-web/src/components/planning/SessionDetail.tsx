/**
 * SessionDetail — right-pane detail view for a selected PlanSession.
 *
 * Shows pipeline, review, approval, emit, and editor tabs.
 * Loads the session via the store on mount.
 */

import { useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import { Loader2, AlertTriangle, ChevronLeft, RefreshCw, Play } from 'lucide-react';
import { Badge } from '../ui/badge';
import { Button } from '../ui/button';
import { Tabs, TabsList, TabsTrigger, TabsContent } from '../ui/tabs';
import { usePlanStore } from '../../stores/plan-store';
import { PipelinePanel } from './PipelinePanel';
import { ReviewPanel } from './ReviewPanel';
import { ApprovalPanel } from './ApprovalPanel';
import { EmitPanel } from './EmitPanel';
import { PlanEditor } from './PlanEditor';
import { EnrichmentPanel } from './EnrichmentPanel';
import { FeasibilityPanel } from './FeasibilityPanel';
import { AnnotationPanel } from './AnnotationPanel';
import { ReadinessPanel } from './ReadinessPanel';
import type { PlanSessionStatus } from '../../shared/types/plan';

const STATUS_BADGE: Record<PlanSessionStatus, { variant: 'success' | 'info' | 'warning' | 'destructive' | 'muted'; label: string }> = {
  ingested: { variant: 'muted', label: 'ingested' },
  processing: { variant: 'info', label: 'processing' },
  reviewing: { variant: 'info', label: 'AI review' },
  processed: { variant: 'info', label: 'processed' },
  failed: { variant: 'destructive', label: 'failed' },
  approved: { variant: 'success', label: 'approved' },
  rejected: { variant: 'destructive', label: 'rejected' },
  emitted: { variant: 'success', label: 'emitted' },
};

interface Props {
  sessionId: string;
  onBack: () => void;
}

export function SessionDetail({ sessionId, onBack }: Props) {
  const { t } = useTranslation('tasks');
  const store = usePlanStore();
  const { currentSession, sessionLoading, error } = store;
  const actionBusy = store.actionBusy;
  const actionError = store.actionErrorSessionId === sessionId ? store.actionError : null;
  // A panel can finish after another plan was opened; do not reload that one.
  const reloadIfOpen = () => {
    if (usePlanStore.getState().currentSession?.session_id === sessionId) {
      store.refreshCurrentSession();
    }
  };

  useEffect(() => {
    store.selectSession(sessionId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionId]);

  if (sessionLoading && !currentSession) {
    return (
      <div role="status" className="flex items-center gap-2 p-8 text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin" aria-hidden />
        <span>Loading session…</span>
      </div>
    );
  }

  if (error && !currentSession) {
    return (
      <div role="alert" className="flex items-center gap-2 p-8 text-destructive">
        <AlertTriangle className="h-4 w-4" aria-hidden />
        <span>{error}</span>
      </div>
    );
  }

  if (!currentSession || currentSession.session_id !== sessionId) {
    return null;
  }

  const session = currentSession;
  const statusMeta = STATUS_BADGE[session.status] ?? { variant: 'muted' as const, label: session.status };
  const canProcess = session.status === 'ingested' || session.status === 'processed' || session.status === 'failed';
  const hasReview = session.review !== null;
  const hasEpic = session.epic !== null;
  const isApprovedOrEmitted = session.status === 'approved' || session.status === 'emitted';

  const enrichment = session.plan?.enrichment;
  const hasEnrichment =
    enrichment != null &&
    (
      (Array.isArray(enrichment.infra) && enrichment.infra.length > 0) ||
      (Array.isArray(enrichment.knowledge) && enrichment.knowledge.length > 0)
    );

  const epic = session.epic;
  const hasFeasibility =
    epic != null &&
    (epic.cost_estimate != null || epic.effort_estimate != null ||
      (epic.access_requirements != null && epic.access_requirements.length > 0));
  const hasAnnotation =
    session.annotation != null && session.annotation.suggestions.length > 0;

  // Readiness gate: show the tab whenever review is present (even if readiness is null,
  // the panel shows a "not evaluated" message which is still useful).
  const hasReadiness = hasReview;

  // Default to 'pipeline' if processed; 'editor' if only ingested
  const defaultTab = hasEpic ? 'pipeline' : 'editor';

  return (
    <div className="flex flex-col gap-4 h-full" data-testid="session-detail">
      {/* Header */}
      <div className="flex items-start gap-3">
        <button
          type="button"
          onClick={onBack}
          aria-label="Back to sessions"
          className="mt-0.5 rounded p-1 text-muted-foreground hover:text-primary transition-colors"
        >
          <ChevronLeft className="h-5 w-5" aria-hidden />
        </button>
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2 flex-wrap">
            <h2 className="text-lg font-semibold text-foreground truncate">
              {session.plan.title}
            </h2>
            <Badge variant={statusMeta.variant}>{statusMeta.label}</Badge>
          </div>
          <p className="font-mono text-xs text-muted-foreground mt-0.5">{session.session_id}</p>
        </div>

        {/* Process button */}
        {canProcess && (
          <Button
            size="sm"
            onClick={() => { void store.actOnSession(sessionId, 'process'); }}
            disabled={sessionLoading || actionBusy !== null}
            data-testid="process-btn"
            aria-label="Process session"
          >
            {sessionLoading || actionBusy === sessionId ? (
              <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" aria-hidden />
            ) : (
              <Play className="mr-1.5 h-3.5 w-3.5" aria-hidden />
            )}
            Process
          </Button>
        )}

        {/* Refresh */}
        <Button
          variant="ghost"
          size="icon"
          onClick={() => store.refreshCurrentSession()}
          disabled={sessionLoading || actionBusy !== null}
          aria-label="Refresh session"
        >
          <RefreshCw className={`h-4 w-4 ${sessionLoading ? 'animate-spin' : ''}`} aria-hidden />
        </Button>
      </div>

      {/* Error banner */}
      {(error || actionError) && (
        <div role="alert" className="rounded-md bg-destructive/10 px-3 py-2 text-sm text-destructive">
          {error || (actionError === 'dismissUnavailable' ? t('pipeline.dismissUnavailable') : actionError)}
        </div>
      )}

      {/* Content tabs */}
      <div className="flex-1 overflow-y-auto">
        <Tabs defaultValue={defaultTab}>
          <TabsList className="flex h-auto flex-wrap justify-start gap-1">
            <TabsTrigger value="editor">Edit</TabsTrigger>
            {hasEpic && <TabsTrigger value="pipeline">Pipeline</TabsTrigger>}
            {hasFeasibility && <TabsTrigger value="feasibility">Feasibility</TabsTrigger>}
            {hasEnrichment && <TabsTrigger value="context">AI Context</TabsTrigger>}
            {hasReview && <TabsTrigger value="review">Review</TabsTrigger>}
            {hasReadiness && <TabsTrigger value="readiness">Readiness</TabsTrigger>}
            {hasAnnotation && <TabsTrigger value="suggestions">Suggestions</TabsTrigger>}
            {hasReview && <TabsTrigger value="approval">Approval</TabsTrigger>}
            {isApprovedOrEmitted && <TabsTrigger value="emit">Emit</TabsTrigger>}
          </TabsList>

          <TabsContent value="editor" className="mt-4">
            <PlanEditor
              session={session}
              onUpdated={reloadIfOpen}
            />
          </TabsContent>

          {hasEpic && (
            <TabsContent value="pipeline" className="mt-4">
              <PipelinePanel session={session} />
            </TabsContent>
          )}

          {hasFeasibility && (
            <TabsContent value="feasibility" className="mt-4">
              <FeasibilityPanel session={session} />
            </TabsContent>
          )}

          {hasEnrichment && (
            <TabsContent value="context" className="mt-4">
              <EnrichmentPanel session={session} />
            </TabsContent>
          )}

          {hasReview && (
            <TabsContent value="review" className="mt-4">
              <ReviewPanel review={session.review!} />
            </TabsContent>
          )}

          {hasReadiness && (
            <TabsContent value="readiness" className="mt-4">
              <ReadinessPanel
                session={session}
                onUpdated={reloadIfOpen}
              />
            </TabsContent>
          )}

          {hasAnnotation && (
            <TabsContent value="suggestions" className="mt-4">
              <AnnotationPanel session={session} />
            </TabsContent>
          )}

          {hasReview && (
            <TabsContent value="approval" className="mt-4">
              <ApprovalPanel
                session={session}
                onUpdated={reloadIfOpen}
              />
            </TabsContent>
          )}

          {isApprovedOrEmitted && (
            <TabsContent value="emit" className="mt-4">
              <EmitPanel
                session={session}
                onUpdated={reloadIfOpen}
              />
            </TabsContent>
          )}
        </Tabs>
      </div>
    </div>
  );
}
