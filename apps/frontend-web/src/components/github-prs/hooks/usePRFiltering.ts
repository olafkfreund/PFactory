/**
 * Hook for filtering and searching GitHub PRs
 */

import { useMemo, useState, useCallback } from 'react';
import type { PRData } from '../../../shared/types/github-api';

export interface PRFilterState {
  searchQuery: string;
  contributors: string[];
}

const DEFAULT_FILTERS: PRFilterState = {
  searchQuery: '',
  contributors: [],
};

export function usePRFiltering(prs: PRData[]) {
  const [filters, setFiltersState] = useState<PRFilterState>(DEFAULT_FILTERS);

  // Derive unique contributors from PRs
  const contributors = useMemo(() => {
    const authorSet = new Set<string>();
    prs.forEach(pr => {
      if (pr.author?.login) {
        authorSet.add(pr.author.login);
      }
    });
    return Array.from(authorSet).sort((a, b) =>
      a.toLowerCase().localeCompare(b.toLowerCase())
    );
  }, [prs]);

  // Filter PRs based on current filters
  const filteredPRs = useMemo(() => {
    return prs.filter(pr => {
      // Search filter - matches title or body
      if (filters.searchQuery) {
        const query = filters.searchQuery.toLowerCase();
        const matchesTitle = pr.title.toLowerCase().includes(query);
        const matchesBody = pr.body?.toLowerCase().includes(query);
        const matchesNumber = pr.number.toString().includes(query);
        if (!matchesTitle && !matchesBody && !matchesNumber) {
          return false;
        }
      }

      // Contributors filter (multi-select)
      if (filters.contributors.length > 0) {
        const authorLogin = pr.author?.login;
        if (!authorLogin || !filters.contributors.includes(authorLogin)) {
          return false;
        }
      }

      return true;
    });
  }, [prs, filters]);

  // Filter setters
  const setSearchQuery = useCallback((query: string) => {
    setFiltersState(prev => ({ ...prev, searchQuery: query }));
  }, []);

  const setContributors = useCallback((contributors: string[]) => {
    setFiltersState(prev => ({ ...prev, contributors }));
  }, []);

  const clearFilters = useCallback(() => {
    setFiltersState(DEFAULT_FILTERS);
  }, []);

  const hasActiveFilters = useMemo(() => {
    return (
      filters.searchQuery !== '' ||
      filters.contributors.length > 0
    );
  }, [filters]);

  return {
    filteredPRs,
    contributors,
    filters,
    setSearchQuery,
    setContributors,
    clearFilters,
    hasActiveFilters,
  };
}
