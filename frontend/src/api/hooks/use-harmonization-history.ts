import { useQuery } from '@tanstack/react-query'
import {
  getApprovalHistory,
  getExecutionHistory,
} from '../services/harmonization-history'

export function useApprovalHistory(
  source: string,
  batchId: string,
) {
  return useQuery({
    queryKey: ['approval-history', source, batchId],
    queryFn: ({ signal }) =>
      getApprovalHistory(source, batchId, signal),
    enabled: Boolean(source && batchId),
    staleTime: 0,
    refetchOnMount: 'always',
  })
}

export function useExecutionHistory(
  source: string,
  batchId: string,
  approvalId: string,
) {
  return useQuery({
    queryKey: [
      'execution-history', source, batchId, approvalId,
    ],
    queryFn: ({ signal }) =>
      getExecutionHistory(
        source, batchId, approvalId, signal,
      ),
    enabled: Boolean(source && batchId && approvalId),
    staleTime: 0,
    refetchOnMount: 'always',
  })
}
