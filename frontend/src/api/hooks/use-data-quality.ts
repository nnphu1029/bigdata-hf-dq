import { useQuery, useMutation } from '@tanstack/react-query'
import {
  getCurrentDQRevision,
  getDQRevisionManifest,
  verifyDQInput,
  getDQHistory,
  getDQStatus,
  getDQManifest,
  submitDQ,
  type DQIdentity,
} from '../services/data-quality'

export function useDQInput(id: DQIdentity | null) {
  return useQuery({
    queryKey: ['dq', 'input', id],
    queryFn: ({ signal }) => verifyDQInput(id!, signal),
    enabled: id !== null,
    staleTime: 300000,
  })
}

export function useDQHistory(source: string, batchId: string) {
  return useQuery({
    queryKey: ['dq', 'history', source, batchId],
    queryFn: ({ signal }) => getDQHistory(source, batchId, signal),
    enabled: Boolean(source && batchId),
    staleTime: 30000,
  })
}

export function useSubmitDQ() {
  return useMutation({
    mutationFn: ({ id, key }: {
      id: DQIdentity
      key: string
    }) => submitDQ(id, key),
    retry: false,
  })
}

export function useDQStatus(runId: string) {
  return useQuery({
    queryKey: ['dq', 'status', runId],
    queryFn: ({ signal }) => getDQStatus(runId, signal),
    enabled: Boolean(runId),
    staleTime: 3000,
    refetchInterval: query => {
      const state = query.state.data?.state

      if (query.state.status === 'error') return 30000
      if (state === 'success' || state === 'failed') return false

      return state === 'queued' ? 3000 : 5000
    },
    refetchIntervalInBackground: false,
  })
}

export function useDQManifest(
  id: DQIdentity | null, dqRunId: string,
) {
  return useQuery({
    queryKey: ['dq', 'manifest', id, dqRunId],
    queryFn: ({ signal }) => getDQManifest(id!, dqRunId, signal),
    enabled: Boolean(id && dqRunId),
    staleTime: 300000,
  })
}


export function useCurrentDQRevision(
  source: string, batchId: string, enabled: boolean,
) {
  return useQuery({
    queryKey: ['dq', 'current', source, batchId],
    queryFn: ({ signal }) =>
      getCurrentDQRevision(source, batchId, signal),
    enabled,
    staleTime: 5000,
    refetchInterval: query => {
      if (query.state.status === 'error') return 30000
      return query.state.data?.status === 'TRANSITIONING'
        ? 5000 : 15000
    },
    refetchIntervalInBackground: false,
    retry: false,
  })
}

export function useDQRevisionManifest(
  id: DQIdentity | null,
  runId: string,
  sha: string,
) {
  return useQuery({
    queryKey: ['dq', 'revision', id, runId, sha],
    queryFn: ({ signal }) =>
      getDQRevisionManifest(id!, runId, sha, signal),
    enabled: Boolean(id && runId && sha),
    staleTime: 300000,
    retry: false,
  })
}
