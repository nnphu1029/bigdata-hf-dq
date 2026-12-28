import { useQuery, useMutation } from '@tanstack/react-query'
import {
  getProposals,
  getProposal,
  getDataset,
  getDatasetReview,
  approveMapping,
  submitHarmonization,
  getHarmonizationStatus,
  getHarmonizationResult,
  getPublishedSilver,
  type ApprovalRequest,
  type HarmonizationRequest,
} from '../services/harmonization'

export function useMappingProposals(
  source: string,
  batchId: string,
  cursor?: string,
) {
  return useQuery({
    queryKey: ['mapping', source, batchId, 'proposals', cursor],
    queryFn: ({ signal }) =>
      getProposals(source, batchId, cursor, signal),
    enabled: Boolean(source && batchId),
    staleTime: 60000,
  })
}

export function useMappingProposal(
  source: string,
  batchId: string,
  proposalId: string,
) {
  return useQuery({
    queryKey: ['mapping', source, batchId, proposalId],
    queryFn: ({ signal }) =>
      getProposal(source, batchId, proposalId, signal),
    enabled: Boolean(source && batchId && proposalId),
    staleTime: 60000,
  })
}

export function useMappingDataset(
  source: string,
  batchId: string,
  proposalId: string,
  datasetId: string,
) {
  return useQuery({
    queryKey: ['mapping', source, batchId, proposalId, datasetId],
    queryFn: ({ signal }) =>
      getDataset(source, batchId, proposalId, datasetId, signal),
    enabled: Boolean(source && batchId && proposalId && datasetId),
    staleTime: 60000,
  })
}

export function useMappingReview(
  source: string,
  batchId: string,
  proposalId: string,
  datasetId: string,
) {
  return useQuery({
    queryKey: [
      'mapping-review', source, batchId, proposalId, datasetId,
    ],
    queryFn: ({ signal }) =>
      getDatasetReview(
        source, batchId, proposalId, datasetId, signal,
      ),
    enabled: Boolean(source && batchId && proposalId && datasetId),
    staleTime: 0,
  })
}

export function useApproveMapping() {
  return useMutation({
    mutationFn: ({
      body,
      idempotencyKey,
    }: {
      body: ApprovalRequest
      idempotencyKey: string
    }) => approveMapping(body, idempotencyKey),
    retry: false,
  })
}

export function useSubmitHarmonization() {
  return useMutation({
    mutationFn: ({
      body,
      idempotencyKey,
    }: {
      body: HarmonizationRequest
      idempotencyKey: string
    }) => submitHarmonization(body, idempotencyKey),
    retry: false,
  })
}

export function useHarmonizationStatus(runId: string) {
  return useQuery({
    queryKey: ['harmonization', 'runs', runId],
    queryFn: ({ signal }) =>
      getHarmonizationStatus(runId, signal),
    enabled: Boolean(runId),
    staleTime: 3000,
    refetchInterval: query => {
      const state = query.state.data?.state

      if (state === 'success' || state === 'failed') {
        return false
      }

      if (query.state.status === 'error') return 30000

      return state === 'queued' ? 3000 : 5000
    },
    refetchIntervalInBackground: false,
  })
}

export function usePublishedSilver(
  source: string,
  batchId: string,
  approvalId: string,
  attemptId: string,
  allowPartial: boolean,
) {
  return useQuery({
    queryKey: [
      'silver', source, batchId, approvalId, attemptId, allowPartial,
    ],
    queryFn: ({ signal }) =>
      getPublishedSilver(
        source, batchId, approvalId, attemptId, allowPartial, signal,
      ),
    enabled: Boolean(
      source && batchId && approvalId && attemptId,
    ),
    staleTime: 300000,
  })
}

export function useHarmonizationResult(runId: string) {
  return useQuery({
    queryKey: ['harmonization', 'result', runId],
    queryFn: ({ signal }) =>
      getHarmonizationResult(runId, signal),
    enabled: Boolean(runId),
    staleTime: 300000,
  })
}
