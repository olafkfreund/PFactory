/**
 * GitHub Stores - Focused state management for GitHub integration
 *
 * This module exports all GitHub-related stores and their utilities.
 * Previously managed by a single monolithic store, now split into:
 * - Issues Store: Issue data and filtering
 * - Investigation Store: Issue investigation workflow
 * - Sync Status Store: GitHub connection status
 */

// Issues Store
export {
  useIssuesStore,
  loadGitHubIssues,
  importGitHubIssues,
  type IssueFilterState
} from './issues-store';

// Investigation Store
export {
  useInvestigationStore,
  investigateGitHubIssue
} from './investigation-store';

// Sync Status Store
export {
  useSyncStatusStore,
  checkGitHubConnection
} from './sync-status-store';

/**
 * Initialize all global GitHub listeners.
 * Call this once at app startup.
 */
export function initializeGitHubListeners(): void {
  // Add global listeners here as needed
}

// Re-export types for convenience
export type {
  GitHubIssue,
  GitHubSyncStatus,
  GitHubInvestigationStatus,
  GitHubInvestigationResult
} from '../../shared/types';
