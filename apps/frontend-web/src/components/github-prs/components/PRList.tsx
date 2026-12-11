import { GitPullRequest, User, Clock, FileDiff } from 'lucide-react';
import { ScrollArea } from '../../ui/scroll-area';
import { Badge } from '../../ui/badge';
import { cn } from '../../../lib/utils';
import type { PRData } from '../hooks/useGitHubPRs';
import { useTranslation } from 'react-i18next';

interface PRListProps {
  prs: PRData[];
  selectedPRNumber: number | null;
  isLoading: boolean;
  error: string | null;
  onSelectPR: (prNumber: number) => void;
}

function formatDate(dateString: string): string {
  const date = new Date(dateString);
  const now = new Date();
  const diffMs = now.getTime() - date.getTime();
  const diffDays = Math.floor(diffMs / (1000 * 60 * 60 * 24));

  if (diffDays === 0) {
    const diffHours = Math.floor(diffMs / (1000 * 60 * 60));
    if (diffHours === 0) {
      const diffMins = Math.floor(diffMs / (1000 * 60));
      return `${diffMins}m ago`;
    }
    return `${diffHours}h ago`;
  }
  if (diffDays === 1) return 'yesterday';
  if (diffDays < 7) return `${diffDays}d ago`;
  if (diffDays < 30) return `${Math.floor(diffDays / 7)}w ago`;
  return date.toLocaleDateString();
}

export function PRList({ prs, selectedPRNumber, isLoading, error, onSelectPR }: PRListProps) {
  const { t } = useTranslation('common');

  if (isLoading && prs.length === 0) {
    return (
      <div className="flex-1 flex items-center justify-center">
        <div className="text-center text-muted-foreground">
          <GitPullRequest className="h-8 w-8 mx-auto mb-2 animate-pulse" />
          <p>{t('prReview.loadingPRs')}</p>
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex-1 flex items-center justify-center p-4">
        <div className="text-center text-destructive">
          <p className="text-sm">{error}</p>
        </div>
      </div>
    );
  }

  if (prs.length === 0) {
    return (
      <div className="flex-1 flex items-center justify-center">
        <div className="text-center text-muted-foreground">
          <GitPullRequest className="h-8 w-8 mx-auto mb-2 opacity-50" />
          <p>{t('prReview.noOpenPRs')}</p>
        </div>
      </div>
    );
  }

  return (
    <ScrollArea className="flex-1">
      <div className="divide-y divide-border">
        {prs.map((pr) => {
          return (
            <button
              key={pr.number}
              onClick={() => onSelectPR(pr.number)}
              className={cn(
                'w-full p-4 text-left transition-colors hover:bg-accent/50',
                selectedPRNumber === pr.number && 'bg-accent/50'
              )}
            >
              <div className="flex items-start gap-3">
                <GitPullRequest className="h-5 w-5 mt-0.5 text-success shrink-0" />
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2 mb-1 flex-wrap">
                    <span className={cn("text-sm", selectedPRNumber === pr.number ? "text-accent-foreground/70" : "text-muted-foreground")}>#{pr.number}</span>
                    <Badge variant="outline" className="text-xs">
                      {pr.headRefName}
                    </Badge>
                  </div>
                  <h3 className="font-medium text-sm truncate">{pr.title}</h3>
                  <div className={cn("flex items-center gap-3 mt-2 text-xs", selectedPRNumber === pr.number ? "text-accent-foreground/70" : "text-muted-foreground")}>
                    <span className="flex items-center gap-1">
                      <User className="h-3 w-3" />
                      {pr.author.login}
                    </span>
                    <span className="flex items-center gap-1">
                      <Clock className="h-3 w-3" />
                      {formatDate(pr.updatedAt)}
                    </span>
                    <span className="flex items-center gap-1">
                      <FileDiff className="h-3 w-3" />
                      <span className="text-success">+{pr.additions}</span>
                      <span className="text-destructive">-{pr.deletions}</span>
                    </span>
                  </div>
                </div>
              </div>
            </button>
          );
        })}
      </div>
    </ScrollArea>
  );
}
