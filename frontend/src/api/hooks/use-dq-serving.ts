import { useQuery } from '@tanstack/react-query'

import {
  getServingSummary,
  getServingFindings,
  getServingFinding,
  getServingGroups,
  getServingTableMetrics,
  type FindingFilters,
} from '@/api/services/dq-serving'

const staleTime = 5 * 60 * 1000

export const dqServingKeys = {
  all: ['dq-serving'] as const,
  run: (runId: string) =>
    ['dq-serving', runId] as const,
}

export function useServingSummary(runId: string) {
  return useQuery({
    queryKey: [...dqServingKeys.run(runId), 'summary'],
    queryFn: ({ signal }) =>
      getServingSummary(runId, signal),
    enabled: Boolean(runId),
    staleTime,
    retry: false,
  })
}

export function useServingFindings(
  runId: string,
  filters: FindingFilters,
  enabled = true,
) {
  return useQuery({
    queryKey: [
      ...dqServingKeys.run(runId),
      'findings',
      filters,
    ],
    queryFn: ({ signal }) =>
      getServingFindings(runId, filters, signal),
    enabled: Boolean(runId) && enabled,
    staleTime,
    retry: false,
  })
}

export function useServingFinding(
  runId: string,
  issueId: string,
) {
  return useQuery({
    queryKey: [
      ...dqServingKeys.run(runId),
      'finding',
      issueId,
    ],
    queryFn: ({ signal }) =>
      getServingFinding(runId, issueId, signal),
    enabled: Boolean(runId && issueId),
    staleTime,
    retry: false,
  })
}

export function useServingGroups(
  runId: string,
  limit = 50,
  offset = 0,
  enabled = true,
) {
  return useQuery({
    queryKey: [
      ...dqServingKeys.run(runId),
      'groups',
      limit,
      offset,
    ],
    queryFn: ({ signal }) =>
      getServingGroups(runId, limit, offset, signal),
    enabled: Boolean(runId) && enabled,
    staleTime,
    retry: false,
  })
}

export function useServingTableMetrics(
  runId: string,
  enabled = true,
) {
  return useQuery({
    queryKey: [
      ...dqServingKeys.run(runId),
      'table-metrics',
    ],
    queryFn: ({ signal }) =>
      getServingTableMetrics(runId, signal),
    enabled: Boolean(runId) && enabled,
    staleTime,
    retry: false,
  })
}
