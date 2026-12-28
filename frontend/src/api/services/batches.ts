import { api } from '../client'
import type { paths } from '../generated/distributed'

export type BatchListResponse =
  paths['/api/v1/batches']['get']['responses'][200]['content']['application/json']

export type BatchDetailResponse =
  paths['/api/v1/batches/{source}/{batch_id}']['get']['responses'][200]['content']['application/json']

export function getBatches(
  params?: URLSearchParams,
  signal?: AbortSignal,
) {
  const query = params?.toString()

  return api.get<BatchListResponse>(
    `/batches${query ? `?${query}` : ''}`,
    signal,
  )
}

export function getBatchDetail(
  source: string,
  batchId: string,
  signal?: AbortSignal,
) {
  return api.get<BatchDetailResponse>(
    `/batches/${encodeURIComponent(source)}/${encodeURIComponent(batchId)}`,
    signal,
  )
}
