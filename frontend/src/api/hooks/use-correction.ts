import { useMutation, useQuery } from '@tanstack/react-query'

import {
  getCorrectionHistory,
  getCorrectionStatus,
  getCorrectionPublication,
  submitCorrection,
  type CorrectionIdentity,
  type RegisteredCorrection,
} from '../services/correction'

export function useCorrectionHistory(
  source: string,
  batchId: string,
) {
  return useQuery({
    queryKey: ['correction', 'history', source, batchId],
    queryFn: ({ signal }) =>
      getCorrectionHistory(source, batchId, signal),
    enabled: Boolean(source && batchId),
    staleTime: 5000,
    refetchInterval: query =>
      query.state.data?.active_executions.length
        ? 5000
        : false,
    refetchIntervalInBackground: false,
  })
}

export function useSubmitCorrection() {
  return useMutation({
    mutationFn: ({ identity, key }: {
      identity: CorrectionIdentity
      key: string
    }) => submitCorrection(identity, key),
    retry: false,
  })
}

export function useCorrectionStatus(runId: string) {
  return useQuery({
    queryKey: ['correction', 'status', runId],
    queryFn: ({ signal }) =>
      getCorrectionStatus(runId, signal),
    enabled: Boolean(runId),
    staleTime: 3000,
    refetchInterval: query => {
      if (query.state.status === 'error') return 30000

      const state = query.state.data?.state

      if (state === 'success' || state === 'failed') {
        return false
      }

      return 5000
    },
    refetchIntervalInBackground: false,
  })
}

export function useCorrectionPublication(
  registered: RegisteredCorrection | null,
) {
  return useQuery({
    queryKey: [
      'correction',
      'publication',
      registered?.correction_run_id,
      registered?.manifest_sha256,
    ],
    queryFn: ({ signal }) =>
      getCorrectionPublication(registered!, signal),
    enabled: registered !== null,
    staleTime: 300000,
  })
}
