import { useQuery, keepPreviousData } from '@tanstack/react-query'
import { getBatches, getBatchDetail } from '../services/batches'
import { queryKeys } from '../query-keys'

export function useBatches(params?: URLSearchParams) {
  const query = new URLSearchParams(params)
  query.sort()

  return useQuery({
    queryKey: queryKeys.batches.list(query.toString()),
    queryFn: ({ signal }) => getBatches(query, signal),
    staleTime: 30_000,
    placeholderData: keepPreviousData,
  })
}

export function useBatchDetail(source: string, batchId: string) {
  return useQuery({
    queryKey: queryKeys.batches.detail(source, batchId),
    queryFn: ({ signal }) =>
      getBatchDetail(source, batchId, signal),
    enabled: Boolean(source && batchId),
    staleTime: 30_000,
  })
}
