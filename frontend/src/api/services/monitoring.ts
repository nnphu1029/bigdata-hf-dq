import { useEffect, useRef } from 'react'
import { request } from '../client'
import { useQuery, useInfiniteQuery } from '@tanstack/react-query'

export interface DiskResource {
  path: string
  total_bytes: number
  used_bytes: number
  usage_percent: number
}

export interface HostResource {
  hostname: string
  status?: string
  collected_at?: string
  cpu_cores?: number
  cpu_percent?: number
  memory_total_bytes?: number
  memory_available_bytes?: number
  memory_percent?: number
  disks?: DiskResource[]
}

export interface SparkWorker {
  host: string
  state: string
  cores_total: number
  cores_used: number
  memory_total_mib: number
  memory_used_mib: number
}

export interface SparkResource {
  status: string
  alive_workers?: number
  cores_total?: number
  cores_used?: number
  memory_total_mib?: number
  memory_used_mib?: number
  workers?: SparkWorker[]
}

export interface ResourcesResponse {
  collected_at: string
  host: HostResource
  remote_host: HostResource
  spark: SparkResource
}

export interface ServiceHealth {
  name: string
  status: string
  latency_ms: number | null
}

export interface SystemHealthResponse {
  collected_at: string
  status: string
  healthy_services: number
  total_services: number
  services: ServiceHealth[]
}

export interface PipelineJob {
  dag_id: string
  run_id: string
  pipeline: string
  state: string
  queued_at: string | null
  start_date: string | null
  end_date: string | null
  duration_seconds: number | null
}

export interface ActivityEvent {
  dag_id: string
  run_id: string
  pipeline: string
  event: string
  state: string
  timestamp: string
}

export interface ActivityResponse {
  collected_at: string
  status: string
  available_dags: number
  total_dags: number
  total_runs: number
  active_jobs: number
  recent_success: number
  recent_failed: number
  jobs: PipelineJob[]
  events: ActivityEvent[]
  dag_status: {
    dag_id: string
    status: string
    total_runs: number | null
  }[]
}

export interface PipelineTask {
  task_id: string
  state: string | null
  try_number: number | null
  map_index: number
}

export interface TasksResponse {
  dag_id: string
  run_id: string
  truncated: boolean
  tasks: PipelineTask[]
}

export interface TechnicalLogsResponse {
  dag_id: string
  run_id: string
  task_id: string
  attempt: number
  mode: string
  returned_events: number
  has_more: boolean
  next_token: string | null
  next_offset: number
  events: {
    level: string
    message: string
  }[]
}

const BASE = '/api/v1/system'

function useRefreshOnStop(
  key: string,
  active: boolean,
  enabled: boolean,
  refetch: () => Promise<unknown>,
) {
  const previous = useRef<{ key: string; active: boolean } | null>(null)

  useEffect(() => {
    const before = previous.current
    previous.current = { key, active }

    if (enabled && before?.key === key && before.active && !active) {
      void refetch()
    }
  }, [key, active, enabled, refetch])
}

export const monitoringKeys = {
  resources: ['monitoring', 'resources'] as const,
  health: ['monitoring', 'health'] as const,
  activity: ['monitoring', 'activity'] as const,
  tasks: (dag: string, run: string) =>
    ['monitoring', 'tasks', dag, run] as const,
  logs: (
    dag: string,
    run: string,
    task: string,
    attempt: number,
  ) => [
    'monitoring', 'logs',
    dag, run, task, attempt,
  ] as const,
}

export function useSystemResources(enabled = true) {
  return useQuery({
    queryKey: monitoringKeys.resources,
    queryFn: ({ signal }) =>
      request<ResourcesResponse>(
        `${BASE}/resources`, { signal },
      ),
    enabled,
    staleTime: 10_000,
    refetchInterval: query =>
      query.state.status === 'error'
        ? 30_000 : 10_000,
    refetchIntervalInBackground: false,
    retry: false,
  })
}

export function useSystemHealth(enabled = true) {
  return useQuery({
    queryKey: monitoringKeys.health,
    queryFn: ({ signal }) =>
      request<SystemHealthResponse>(
        `${BASE}/health`, { signal },
      ),
    enabled,
    staleTime: 30_000,
    refetchInterval: 30_000,
    refetchIntervalInBackground: false,
    retry: false,
  })
}

export function useSystemActivity(enabled = true) {
  return useQuery({
    queryKey: monitoringKeys.activity,
    queryFn: ({ signal }) =>
      request<ActivityResponse>(
        `${BASE}/activity`, { signal },
      ),
    enabled,
    staleTime: 5_000,
    refetchInterval: query =>
      query.state.status === 'error'
        || query.state.data?.status !== 'available'
        ? 30_000
        : query.state.data?.active_jobs
          ? 5_000 : 30_000,
    refetchIntervalInBackground: false,
    retry: false,
  })
}

export function useSystemTasks(
  dag: string,
  run: string,
  enabled = true,
  active: boolean | null = false,
) {
  const query = useQuery({
    queryKey: monitoringKeys.tasks(dag, run),
    queryFn: ({ signal }) => {
      const params = new URLSearchParams({
        dag_id: dag,
        run_id: run,
      })

      return request<TasksResponse>(
        `${BASE}/tasks?${params}`, { signal },
      )
    },
    enabled: enabled && Boolean(dag && run),
    staleTime: 5_000,
    refetchInterval: q => {
      const shouldPoll = active ?? Boolean(
        q.state.data?.tasks.some(task =>
          ['running', 'queued', 'up_for_retry', 'up_for_reschedule', 'restarting']
            .includes(task.state ?? ''),
        ),
      )

      if (!shouldPoll) return false
      return q.state.status === 'error' ? 30_000 : 5_000
    },
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: active !== false,
    retry: false,
  })

  useRefreshOnStop(
    JSON.stringify([dag, run]),
    active === true,
    enabled && Boolean(dag && run),
    query.refetch,
  )

  return query
}

export function useTechnicalLogs(
  dag: string,
  run: string,
  task: string,
  attempt: number,
  enabled = true,
  liveState: string | null = null,
) {
  const query = useInfiniteQuery({
    queryKey: monitoringKeys.logs(
      dag, run, task, attempt,
    ),
    initialPageParam: {
      token: null as string | null,
      offset: 0,
    },
    queryFn: ({ signal, pageParam }) => {
      const params = new URLSearchParams({
        dag_id: dag,
        run_id: run,
        task_id: task,
        attempt: String(attempt),
        offset: String(pageParam.offset),
      })

      if (pageParam.token) {
        params.set('token', pageParam.token)
      }

      return request<TechnicalLogsResponse>(
        `${BASE}/logs?${params}`, { signal },
      )
    },
    getNextPageParam: lastPage =>
      lastPage.has_more
        ? {
            token: lastPage.next_token,
            offset: lastPage.next_offset,
          }
        : undefined,
    enabled: enabled
      && Boolean(dag && run && task)
      && attempt >= 1,
    staleTime: liveState ? 0 : 30_000,
    gcTime: 120_000,
    refetchInterval: q => {
      if (!liveState) return false

      const interval = liveState === 'running' ? 3000 : 5000
      const pages = q.state.data?.pages.length ?? 1

      return Math.max(
        q.state.status === 'error' ? 30_000 : interval,
        interval * pages,
      )
    },
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: Boolean(liveState),
    refetchOnReconnect: Boolean(liveState),
    retry: false,
  })

  useRefreshOnStop(
    JSON.stringify([dag, run, task, attempt]),
    Boolean(liveState),
    enabled && Boolean(dag && run && task) && attempt >= 1,
    query.refetch,
  )

  return query
}
