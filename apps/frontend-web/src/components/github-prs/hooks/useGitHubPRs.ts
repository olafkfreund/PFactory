import { useState, useEffect, useCallback } from 'react';
import type { PRData } from '../../../shared/types/github-api';

// Re-export types for consumers
export type { PRData };

interface UseGitHubPRsResult {
  prs: PRData[];
  isLoading: boolean;
  isInitialLoading: boolean;
  error: string | null;
  selectedPR: PRData | null;
  selectedPRNumber: number | null;
  isConnected: boolean;
  repoFullName: string | null;
  selectPR: (prNumber: number | null) => void;
  refresh: () => Promise<void>;
  postComment: (prNumber: number, body: string) => Promise<boolean>;
  approvePR: (prNumber: number, body: string) => Promise<boolean>;
  mergePR: (prNumber: number, mergeMethod?: 'merge' | 'squash' | 'rebase') => Promise<boolean>;
  assignPR: (prNumber: number, username: string) => Promise<boolean>;
}

export function useGitHubPRs(projectId?: string): UseGitHubPRsResult {
  const [prs, setPrs] = useState<PRData[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [isInitialLoading, setIsInitialLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedPRNumber, setSelectedPRNumber] = useState<number | null>(null);
  const [isConnected, setIsConnected] = useState(false);
  const [repoFullName, setRepoFullName] = useState<string | null>(null);

  const selectedPR = prs.find(pr => pr.number === selectedPRNumber) || null;

  // Check connection and fetch PRs
  const fetchPRs = useCallback(async () => {
    if (!projectId) return;

    setIsLoading(true);
    setError(null);

    try {
      // First check connection
      const connectionResult = await window.API.checkGitHubConnection(projectId);
      if (connectionResult.success && connectionResult.data) {
        setIsConnected(connectionResult.data.connected);
        setRepoFullName(connectionResult.data.repoFullName || null);

        if (connectionResult.data.connected) {
          // Fetch PRs
          const result = await window.API.github.listPRs(projectId);
          if (result) {
            setPrs(result);
          }
        }
      } else {
        setIsConnected(false);
        setRepoFullName(null);
        setError(connectionResult.error || 'Failed to check connection');
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to fetch PRs');
      setIsConnected(false);
    } finally {
      setIsLoading(false);
      setIsInitialLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    fetchPRs();
  }, [fetchPRs]);

  const selectPR = useCallback((prNumber: number | null) => {
    setSelectedPRNumber(prNumber);
  }, []);

  const refresh = useCallback(async () => {
    await fetchPRs();
  }, [fetchPRs]);

  const postComment = useCallback(async (prNumber: number, body: string): Promise<boolean> => {
    if (!projectId) return false;

    try {
      return await window.API.github.postPRComment(projectId, prNumber, body);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to post comment');
      return false;
    }
  }, [projectId]);

  const approvePR = useCallback(async (prNumber: number, body: string): Promise<boolean> => {
    if (!projectId) return false;

    try {
      return await window.API.github.approvePR(projectId, prNumber, body);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to approve PR');
      return false;
    }
  }, [projectId]);

  const mergePR = useCallback(async (prNumber: number, mergeMethod: 'merge' | 'squash' | 'rebase' = 'squash'): Promise<boolean> => {
    if (!projectId) return false;

    try {
      const success = await window.API.github.mergePR(projectId, prNumber, mergeMethod);
      if (success) {
        // Refresh PR list after merge
        await fetchPRs();
      }
      return success;
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to merge PR');
      return false;
    }
  }, [projectId, fetchPRs]);

  const assignPR = useCallback(async (prNumber: number, username: string): Promise<boolean> => {
    if (!projectId) return false;

    try {
      const success = await window.API.github.assignPR(projectId, prNumber, username);
      if (success) {
        // Refresh PR list to update assignees
        await fetchPRs();
      }
      return success;
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to assign user');
      return false;
    }
  }, [projectId, fetchPRs]);

  return {
    prs,
    isLoading,
    isInitialLoading,
    error,
    selectedPR,
    selectedPRNumber,
    isConnected,
    repoFullName,
    selectPR,
    refresh,
    postComment,
    approvePR,
    mergePR,
    assignPR,
  };
}
