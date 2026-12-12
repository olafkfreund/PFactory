/**
 * ProvidersPanel — lists /api/plan/meta/providers and /api/plan/meta/adapters,
 * with per-project source toggles when scoped to a project and editable.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Loader2, AlertTriangle, Cpu, Wrench, Database, Check } from 'lucide-react';
import { Badge } from '../ui/badge';
import { Button } from '../ui/button';
import { Switch } from '../ui/switch';
import {
  getProviders,
  getAdapters,
  setDisabledPlanSources,
  type AdaptersResponse,
} from '../../lib/planning-api';

interface Props {
  projectId?: string;
  fetchFn?: typeof fetch;
}

type SourceKind = 'adapter' | 'connector';

function setsEqual(a: Set<string>, b: Set<string>): boolean {
  if (a.size !== b.size) return false;
  for (const item of a) {
    if (!b.has(item)) return false;
  }
  return true;
}

export function ProvidersPanel({ projectId, fetchFn }: Props) {
  const { t } = useTranslation('settings');
  const [providers, setProviders] = useState<string[]>([]);
  const [infraAdapters, setInfraAdapters] = useState<string[]>([]);
  const [knowledgeConnectors, setKnowledgeConnectors] = useState<string[]>([]);
  const [hasScope, setHasScope] = useState(false);
  const [enabledAdapters, setEnabledAdapters] = useState<Set<string>>(() => new Set());
  const [enabledConnectors, setEnabledConnectors] = useState<Set<string>>(() => new Set());
  const [serverDisabledAdapters, setServerDisabledAdapters] = useState<Set<string>>(
    () => new Set(),
  );
  const [serverDisabledConnectors, setServerDisabledConnectors] = useState<Set<string>>(
    () => new Set(),
  );
  const [draftDisabledAdapters, setDraftDisabledAdapters] = useState<Set<string>>(
    () => new Set(),
  );
  const [draftDisabledConnectors, setDraftDisabledConnectors] = useState<Set<string>>(
    () => new Set(),
  );
  const [canEdit, setCanEdit] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saveSuccess, setSaveSuccess] = useState(false);

  const mountedRef = useRef(true);
  const activeProjectIdRef = useRef<string | undefined>(projectId);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const applyAdaptersResponse = useCallback((ad: AdaptersResponse) => {
    setInfraAdapters(ad.infra_adapters);
    setKnowledgeConnectors(ad.knowledge_connectors);
    if (ad.enabled) {
      setHasScope(true);
      setEnabledAdapters(new Set(ad.enabled.adapters));
      setEnabledConnectors(new Set(ad.enabled.connectors));
      const disabledAdapters = new Set(ad.disabled?.adapters ?? []);
      const disabledConnectors = new Set(ad.disabled?.connectors ?? []);
      setServerDisabledAdapters(disabledAdapters);
      setServerDisabledConnectors(disabledConnectors);
      setDraftDisabledAdapters(new Set(disabledAdapters));
      setDraftDisabledConnectors(new Set(disabledConnectors));
      setCanEdit(Boolean(ad.can_edit));
    } else {
      setHasScope(false);
      setEnabledAdapters(new Set());
      setEnabledConnectors(new Set());
      setServerDisabledAdapters(new Set());
      setServerDisabledConnectors(new Set());
      setDraftDisabledAdapters(new Set());
      setDraftDisabledConnectors(new Set());
      setCanEdit(false);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    activeProjectIdRef.current = projectId;
    setLoading(true);
    setError(null);
    setSaving(false);
    setSaveError(null);
    setSaveSuccess(false);

    Promise.all([getProviders({ fetchFn }), getAdapters({ fetchFn, projectId })])
      .then(([pr, ad]) => {
        if (!cancelled) {
          setProviders(pr.providers);
          applyAdaptersResponse(ad);
          setLoading(false);
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : String(err));
          setLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [fetchFn, projectId, applyAdaptersResponse]);

  const isDirty =
    !setsEqual(draftDisabledAdapters, serverDisabledAdapters) ||
    !setsEqual(draftDisabledConnectors, serverDisabledConnectors);

  function handleToggle(kind: SourceKind, name: string, checked: boolean) {
    setSaveSuccess(false);
    setSaveError(null);
    const setter = kind === 'adapter' ? setDraftDisabledAdapters : setDraftDisabledConnectors;
    setter((prev) => {
      const next = new Set(prev);
      if (checked) {
        next.delete(name);
      } else {
        next.add(name);
      }
      return next;
    });
  }

  async function handleSave() {
    if (!projectId) return;
    const targetProjectId = projectId;
    setSaving(true);
    setSaveError(null);
    setSaveSuccess(false);
    try {
      await setDisabledPlanSources(
        targetProjectId,
        {
          adapters: [...draftDisabledAdapters].filter((name) => enabledAdapters.has(name)).sort(),
          connectors: [...draftDisabledConnectors].filter((name) => enabledConnectors.has(name)).sort(),
        },
        { fetchFn },
      );
      const refreshed = await getAdapters({ fetchFn, projectId: targetProjectId });
      if (!mountedRef.current || activeProjectIdRef.current !== targetProjectId) return;
      applyAdaptersResponse(refreshed);
      setSaveSuccess(true);
    } catch (err: unknown) {
      if (!mountedRef.current || activeProjectIdRef.current !== targetProjectId) return;
      setSaveError(err instanceof Error ? err.message : String(err));
    } finally {
      if (mountedRef.current && activeProjectIdRef.current === targetProjectId) {
        setSaving(false);
      }
    }
  }

  function renderSourceList(
    kind: SourceKind,
    items: string[],
    enabledSet: Set<string>,
    disabledSet: Set<string>,
    emptyLabel: string,
  ) {
    if (items.length === 0) {
      return <p className="text-sm text-muted-foreground">{emptyLabel}</p>;
    }

    if (!hasScope) {
      return (
        <div className="flex flex-wrap gap-2">
          {items.map((name) => (
            <Badge key={name} variant="secondary" className="font-mono">
              {name}
            </Badge>
          ))}
        </div>
      );
    }

    return (
      <ul className="divide-y divide-border rounded-lg border border-border">
        {items.map((name) => {
          const isDeploymentEnabled = enabledSet.has(name);
          const isDisabled = disabledSet.has(name);

          let statusBadge: React.ReactNode;
          if (!isDeploymentEnabled) {
            statusBadge = (
              <Badge variant="muted">
                {t('projectSections.planSources.providersPanel.status.notEnabled')}
              </Badge>
            );
          } else if (isDisabled) {
            statusBadge = (
              <Badge variant="warning">
                {t('projectSections.planSources.providersPanel.status.offForProject')}
              </Badge>
            );
          } else {
            statusBadge = (
              <Badge variant="success">
                {t('projectSections.planSources.providersPanel.status.on')}
              </Badge>
            );
          }

          return (
            <li
              key={name}
              data-testid={`source-row-${kind}-${name}`}
              className="flex items-center justify-between gap-3 px-3 py-2.5"
            >
              <span className="font-mono text-sm text-foreground">{name}</span>
              <div className="flex items-center gap-3">
                {statusBadge}
                {canEdit && isDeploymentEnabled && (
                  <Switch
                    checked={!isDisabled}
                    disabled={saving}
                    onCheckedChange={(checked) => {
                      handleToggle(kind, name, checked);
                    }}
                    aria-label={t('projectSections.planSources.providersPanel.toggleAriaLabel', {
                      source: name,
                    })}
                  />
                )}
              </div>
            </li>
          );
        })}
      </ul>
    );
  }

  if (loading) {
    return (
      <div role="status" className="flex items-center gap-2 p-6 text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin" aria-hidden />
        <span>{t('projectSections.planSources.providersPanel.loading')}</span>
      </div>
    );
  }

  if (error) {
    return (
      <div role="alert" className="flex items-center gap-2 p-6 text-destructive">
        <AlertTriangle className="h-4 w-4" aria-hidden />
        <span>{error}</span>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-6" data-testid="providers-panel">
      {/* LLM Providers */}
      <section>
        <h3 className="flex items-center gap-2 text-sm font-semibold text-foreground mb-3">
          <Cpu className="h-4 w-4 text-muted-foreground" aria-hidden />
          {t('projectSections.planSources.providersPanel.llmProviders', {
            count: providers.length,
          })}
        </h3>
        {providers.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            {t('projectSections.planSources.providersPanel.noProviders')}
          </p>
        ) : (
          <div className="flex flex-wrap gap-2">
            {providers.map((p) => (
              <Badge key={p} variant="info" className="font-mono">
                {p}
              </Badge>
            ))}
          </div>
        )}
      </section>

      {/* Infra adapters */}
      <section>
        <h3 className="flex items-center gap-2 text-sm font-semibold text-foreground mb-3">
          <Wrench className="h-4 w-4 text-muted-foreground" aria-hidden />
          {t('projectSections.planSources.providersPanel.infraAdapters', {
            count: infraAdapters.length,
          })}
        </h3>
        {renderSourceList(
          'adapter',
          infraAdapters,
          enabledAdapters,
          draftDisabledAdapters,
          t('projectSections.planSources.providersPanel.noInfraAdapters'),
        )}
      </section>

      {/* Knowledge connectors */}
      <section>
        <h3 className="flex items-center gap-2 text-sm font-semibold text-foreground mb-3">
          <Database className="h-4 w-4 text-muted-foreground" aria-hidden />
          {t('projectSections.planSources.providersPanel.knowledgeConnectors', {
            count: knowledgeConnectors.length,
          })}
        </h3>
        {renderSourceList(
          'connector',
          knowledgeConnectors,
          enabledConnectors,
          draftDisabledConnectors,
          t('projectSections.planSources.providersPanel.noKnowledgeConnectors'),
        )}
      </section>

      {canEdit && Boolean(projectId) && (
        <div className="flex flex-col gap-3 border-t border-border pt-4">
          {saveError && (
            <div role="alert" className="flex items-center gap-2 text-sm text-destructive">
              <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden />
              <span>{saveError}</span>
            </div>
          )}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-xs text-muted-foreground">
              {t('projectSections.planSources.providersPanel.nextProcessingNote')}
            </p>
            <div className="flex items-center gap-3">
              {saveSuccess && !isDirty && (
                <span className="flex items-center gap-1 text-xs text-success" role="status">
                  <Check className="h-3.5 w-3.5" aria-hidden />
                  {t('projectSections.planSources.providersPanel.saved')}
                </span>
              )}
              <Button
                type="button"
                size="sm"
                disabled={saving || !isDirty}
                onClick={() => {
                  void handleSave();
                }}
              >
                {saving
                  ? t('projectSections.planSources.providersPanel.saving')
                  : t('projectSections.planSources.providersPanel.save')}
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
