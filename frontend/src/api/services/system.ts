import { request } from '../client'
import type { paths } from '../generated/distributed'

export type HealthResponse =
  paths['/health']['get']['responses'][200]['content']['application/json']

export function getHealth(signal?: AbortSignal) {
  return request<HealthResponse>('/health', { signal })
}
