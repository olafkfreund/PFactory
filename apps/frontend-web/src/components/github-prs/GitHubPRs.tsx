import { GitPullRequest, RefreshCw, ExternalLink, Settings } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { useProjectStore } from '../../stores/project-store';
import { useGitHubPRs, usePRFiltering } from './hooks';
import { PRList, PRDetail, PRFilterBar } from './components';
import { Button } from '../ui/button';
import { ResizablePanels } from '../ui/resizable-panels';

interface GitHubPRsProps {
  onOpenSettings?: () => void;
  isActive?: boolean;
}

const PROVIDER_LABEL: Record<string, string> = {
  github: 'GitHub',
  gitlab: 'GitLab',
  azure_devops: 'Azure DevOps',
};

function NotConnectedState({
  error,
  onOpenSettings,
  provider,
  t
}: {
  error: string | null;
  onOpenSettings?: () => void;
  provider?: string;
  t: (key: string, opts?: Record<string, unknown>) => string;
}) {
  const providerLabel = PROVIDER_LABEL[provider ?? 'github'] ?? 'GitHub';
  return (
    <div className="flex-1 flex items-center justify-center p-8">
      <div className="text-center max-w-md">
        <GitPullRequest className="h-12 w-12 mx-auto mb-4 text-muted-foreground opacity-50" />
        <h3 className="text-lg font-medium mb-2">{t('prReview.notConnected', { provider: providerLabel })}</h3>
        <p className="text-sm text-muted-foreground mb-4">
          {error || t('prReview.connectPrompt', { provider: providerLabel })}
        </p>
        {onOpenSettings && (
          <Button onClick={onOpenSettings} variant="outline">
            <Settings className="h-4 w-4 mr-2" />
            {t('prReview.openSettings')}
          </Button>
        )}
      </div>
    </div>
  );
}

function EmptyState({ message }: { message: string }) {
  return (
    <div className="flex-1 flex items-center justify-center">
      <div className="text-center text-muted-foreground">
        <GitPullRequest className="h-8 w-8 mx-auto mb-2 opacity-50" />
        <p>{message}</p>
      </div>
    </div>
  );
}

export function GitHubPRs({ onOpenSettings, isActive: _isActive = false }: GitHubPRsProps) {
  const { t } = useTranslation('common');
  const projects = useProjectStore((state) => state.projects);
  const selectedProjectId = useProjectStore((state) => state.selectedProjectId);
  const selectedProject = projects.find((p) => p.id === selectedProjectId);

  const {
    prs,
    isLoading,
    isInitialLoading,
    error,
    selectedPRNumber,
    selectPR,
    refresh,
    isConnected,
    repoFullName,
  } = useGitHubPRs(selectedProject?.id);

  const selectedPR = prs.find(pr => pr.number === selectedPRNumber);

  // PR filtering
  const {
    filteredPRs,
    contributors,
    filters,
    setSearchQuery,
    setContributors,
    clearFilters,
    hasActiveFilters,
  } = usePRFiltering(prs);

  // Initial loading state - show while first connection check is in progress
  if (isInitialLoading) {
    const providerLabel = PROVIDER_LABEL[selectedProject?.settings?.gitProvider ?? 'github'] ?? 'GitHub';
    return (
      <div className="flex-1 flex items-center justify-center p-8">
        <div className="text-center">
          <GitPullRequest className="h-8 w-8 mx-auto mb-3 text-muted-foreground animate-pulse" />
          <p className="text-sm text-muted-foreground">{t('prReview.connectingTo', { provider: providerLabel })}</p>
        </div>
      </div>
    );
  }

  // Not connected state
  if (!isConnected) {
    return <NotConnectedState error={error} onOpenSettings={onOpenSettings} provider={selectedProject?.settings?.gitProvider} t={t} />;
  }

  return (
    <div className="flex-1 flex flex-col h-full">
      {/* Header */}
      <div className="flex items-center justify-between px-4 py-3 border-b border-border">
        <div className="flex items-center gap-3">
          <h2 className="text-sm font-medium flex items-center gap-2">
            <GitPullRequest className="h-4 w-4" />
            {t('prReview.pullRequests')}
          </h2>
          {repoFullName && (
            <a
              href={`https://github.com/${repoFullName}/pulls`}
              target="_blank"
              rel="noopener noreferrer"
              className="text-xs text-muted-foreground hover:text-foreground flex items-center gap-1"
            >
              {repoFullName}
              <ExternalLink className="h-3 w-3" />
            </a>
          )}
          <span className="text-xs text-muted-foreground">
            {prs.length} {t('prReview.open')}
          </span>
        </div>
        <Button
          variant="ghost"
          size="icon"
          onClick={refresh}
          disabled={isLoading}
        >
          <RefreshCw className={`h-4 w-4 ${isLoading ? 'animate-spin' : ''}`} />
        </Button>
      </div>

      {/* Content - Resizable split panels */}
      <ResizablePanels
        defaultLeftWidth={50}
        minLeftWidth={30}
        maxLeftWidth={70}
        storageKey="github-prs-panel-width"
        leftPanel={
          <div className="flex flex-col h-full">
            <PRFilterBar
              filters={filters}
              contributors={contributors}
              hasActiveFilters={hasActiveFilters}
              onSearchChange={setSearchQuery}
              onContributorsChange={setContributors}
              onClearFilters={clearFilters}
            />
            <PRList
              prs={filteredPRs}
              selectedPRNumber={selectedPRNumber}
              isLoading={isLoading}
              error={error}
              onSelectPR={selectPR}
            />
          </div>
        }
        rightPanel={
          selectedPR ? (
            <PRDetail pr={selectedPR} />
          ) : (
            <EmptyState message={t('prReview.selectPRToView')} />
          )
        }
      />
    </div>
  );
}
