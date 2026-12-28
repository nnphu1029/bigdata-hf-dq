import { api } from '../client'
import { batchListSchema } from '../schemas/batch'
import type { paths } from '../generated/distributed'

export type BatchListResponse =
  paths['/api/v1/batches']['get']['responses'][200]['content']['application/json']

export type BatchDetailResponse =
  paths['/api/v1/batches/{source}/{batch_id}']['get']['responses'][200]['content']['application/json']

export async function getBatches(
  params?: URLSearchParams,
  signal?: AbortSignal,
) {
  const query = params?.toString()

  const response = await api.get<BatchListResponse>(
    `/batches${query ? `?${query}` : ''}`,
    signal,
  )

  return batchListSchema.parse(response)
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
