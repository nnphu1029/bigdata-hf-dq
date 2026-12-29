import { useEffect, useRef } from 'react'
import { ViewLogsButton } from '../../../shared/components/ViewLogsButton'
import { useWorkspaceStore } from '../../../stores/workspace'
import { useQueryClient } from '@tanstack/react-query'
import { monitoringKeys } from '../../../api/services/monitoring'
import { useTranslation } from 'react-i18next'
import {
  useSystemActivity,
  useSystemResources,
  useSystemTasks,
  useTechnicalLogs,
} from '../../../api/services/monitoring'
import type {
  PipelineJob,
} from '../../../api/services/monitoring'
import { QueryState } from '../../../shared/components/QueryState'
import { HostCard, SparkCard } from './ResourceCards'

function StateLabel({ state }: { state: string | null }) {
  const { t } = useTranslation()

  const color =
    state === 'success' ? 'text-success'
      : state === 'failed' || state === 'upstream_failed'
        ? 'text-destructive'
        : state === 'running' || state === 'queued'
          ? 'text-primary'
          : 'text-muted-foreground'

  return (
    <span className={`inline-flex items-center gap-1.5 ${color}`}>
      <span className="size-1.5 rounded-full bg-current" />
      {t(state ?? 'Unknown')}
    </span>
  )
}

function formatTime(value?: string | null) {
  if (!value) return '—'

  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? '—'
    : date.toLocaleString()
}

function formatDuration(seconds?: number | null) {
  if (seconds == null || !Number.isFinite(seconds)) return '—'
  if (seconds < 60) return `${seconds.toFixed(1)}s`

  return `${Math.floor(seconds / 60)}m ${Math.floor(seconds % 60)}s`
}

export function TimelineView() {
  const { t } = useTranslation()
  const query = useSystemActivity()

  if (!query.data) {
    return (
      <QueryState
        state={query.isError ? 'error' : 'loading'}
        onRetry={() => void query.refetch()}
      />
    )
  }

  return (
    <div className="space-y-2">
      {(query.isError || query.data.status !== 'available') && (
        <p className="text-xs text-warning">
          {t('Activity data may be incomplete or stale')}
        </p>
      )}

      {query.data.events.length === 0 ? (
        <QueryState state="empty" />
      ) : (
        query.data.events.map((event, index) => (
          <div
            key={`${event.run_id}-${event.timestamp}-${index}`}
            className="flex flex-wrap items-center justify-between gap-2 border-b px-2 py-2 last:border-0"
          >
            <div className="min-w-0">
              <span className="font-medium">
                {event.pipeline}
              </span>
              <span className="ml-2 text-muted-foreground">
                {t(event.event)}
              </span>
            </div>

            <div className="flex items-center gap-4">
              <StateLabel state={event.state} />
              <span className="tabular-nums text-muted-foreground">
                {formatTime(event.timestamp)}
              </span>
            </div>
          </div>
        ))
      )}
    </div>
  )
}

export function JobsView() {
  const { t } = useTranslation()
  const query = useSystemActivity()

  if (!query.data) {
    return (
      <QueryState
        state={query.isError ? 'error' : 'loading'}
        onRetry={() => void query.refetch()}
      />
    )
  }

  const data = query.data
  const complete = data.status === 'available'

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-4">
        <span className="text-primary">
          {t('Active jobs')}: {complete ? data.active_jobs : '—'}
        </span>
        <span className="text-success">
          {t('Recent success')}: {complete ? data.recent_success : '—'}
        </span>
        <span className="text-destructive">
          {t('Recent failed')}: {complete ? data.recent_failed : '—'}
        </span>
      </div>

      {(query.isError || !complete) && (
        <p className="text-warning">
          {t('Activity data may be incomplete or stale')}
        </p>
      )}

      {data.jobs.length === 0 ? (
        <QueryState state="empty" />
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left">
            <thead className="border-b text-muted-foreground">
              <tr>
                <th className="p-2">{t('Pipeline')}</th>
                <th className="p-2">{t('Status')}</th>
                <th className="p-2">{t('Started')}</th>
                <th className="p-2">{t('Duration')}</th>
              </tr>
            </thead>
            <tbody>
              {data.jobs.map(job => (
                <tr
                  key={`${job.dag_id}-${job.run_id}`}
                  className="border-b last:border-0"
                >
                  <td className="p-2 font-medium" title={job.run_id}>
                    <ViewLogsButton
                      dagId={job.dag_id}
                      runId={job.run_id}
                      label={job.pipeline}
                    />
                  </td>
                  <td className="p-2">
                    <StateLabel state={job.state} />
                  </td>
                  <td className="p-2">
                    {formatTime(job.start_date)}
                  </td>
                  <td className="p-2 tabular-nums">
                    {formatDuration(job.duration_seconds)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

function jobKey(job: PipelineJob) {
  return JSON.stringify([job.dag_id, job.run_id])
}

function resolveSelectedJob(value: string): PipelineJob | undefined {
  try {
    const parts: unknown = JSON.parse(value)

    if (
      !Array.isArray(parts) || parts.length !== 2
      || typeof parts[0] !== 'string'
      || typeof parts[1] !== 'string'
      || !parts[0] || !parts[1]
    ) return undefined

    return {
      dag_id: parts[0],
      run_id: parts[1],
      pipeline: parts[0],
      state: 'unknown',
      queued_at: null,
      start_date: null,
      end_date: null,
      duration_seconds: null,
    }
  } catch {
    return undefined
  }
}

const selectClass =
  'min-w-0 rounded-md border bg-background px-2 py-1.5 text-xs'

export function LogsView() {
  const { t } = useTranslation()
  const activity = useSystemActivity()

  const queryClient = useQueryClient()

  const selectedJob = useWorkspaceStore(s => s.selectedJob)
  const selectedTask = useWorkspaceStore(s => s.selectedTask)
  const requestedAttempt = useWorkspaceStore(s => s.attempt)

  const setSelectedJob = useWorkspaceStore(s => s.setSelectedJob)
  const setSelectedTask = useWorkspaceStore(s => s.setSelectedTask)
  const setAttempt = useWorkspaceStore(s => s.setAttempt)

  const jobs = activity.data?.jobs ?? []
  const listedJob = jobs.find(item => jobKey(item) === selectedJob)
  const job = listedJob ?? resolveSelectedJob(selectedJob)
  const jobOptions = job && !listedJob ? [job, ...jobs] : jobs

  const jobActive = job?.state === 'running' || job?.state === 'queued'

  const tasks = useSystemTasks(
    job?.dag_id ?? '',
    job?.run_id ?? '',
    Boolean(job),
    job?.state === 'unknown' ? null : jobActive,
  )

  const availableTasks = tasks.data?.tasks ?? []
  const defaultTask =
    availableTasks.find(item => item.state === 'running')
    ?? availableTasks.find(item => (item.try_number ?? 0) > 0)
    ?? availableTasks[0]

  const task = selectedTask
    ? availableTasks.find(item => item.task_id === selectedTask)
    : defaultTask

  const attempts = Math.max(0, task?.try_number ?? 0)
  const attempt = requestedAttempt > 0 && requestedAttempt <= attempts
    ? requestedAttempt
    : attempts

  const liveState =
    (jobActive || job?.state === 'unknown') && attempt === attempts
      && ['running', 'queued', 'up_for_retry', 'up_for_reschedule', 'restarting']
        .includes(task?.state ?? '')
      ? task?.state ?? null
      : null

  const logs = useTechnicalLogs(
    job?.dag_id ?? '',
    job?.run_id ?? '',
    task?.task_id ?? '',
    attempt,
    Boolean(job && task && attempt <= attempts),
    liveState,
  )

  const events = logs.data?.pages.flatMap(
    page => page.events,
  ) ?? []

  const logEnd = useRef<HTMLDivElement>(null)
  const { hasNextPage, isFetching, isError, fetchNextPage } = logs

  useEffect(() => {
    const target = logEnd.current

    if (!target || !hasNextPage || isFetching || isError) return

    const observer = new IntersectionObserver(entries => {
      if (
        entries.some(entry => entry.isIntersecting)
        && document.visibilityState === 'visible'
      ) {
        void fetchNextPage({ cancelRefetch: false })
      }
    })

    observer.observe(target)
    return () => observer.disconnect()
  }, [hasNextPage, isFetching, isError, fetchNextPage])

  function refreshLogs() {
    if (!job || !task) return

    void queryClient.resetQueries({
      queryKey: monitoringKeys.logs(
        job.dag_id,
        job.run_id,
        task.task_id,
        attempt,
      ),
      exact: true,
    })
  }

  if (!activity.data && !job) {
    return (
      <QueryState
        state={activity.isError ? 'error' : 'loading'}
        onRetry={() => void activity.refetch()}
      />
    )
  }

  return (
    <div className="space-y-3">
      {(activity.isError || activity.data?.status !== 'available') && (
        <p className="text-warning">
          {t('Activity data may be incomplete or stale')}
        </p>
      )}

      <div className="grid gap-2 sm:grid-cols-3">
        <select
          aria-label={t('Select job')}
          className={selectClass}
          value={job ? selectedJob : ''}
          onChange={event => {
            setSelectedJob(event.target.value)
          }}
        >
          <option value="">{t('Select job')}</option>
          {jobOptions.map(item => (
            <option key={jobKey(item)} value={jobKey(item)}>
              {item.pipeline} — {item.state} — {formatTime(item.start_date)}
            </option>
          ))}
        </select>

        <select
          aria-label={t('Select task')}
          className={selectClass}
          value={task?.task_id ?? ''}
          disabled={!job || !tasks.data}
          onChange={event => {
            setSelectedTask(event.target.value)
          }}
        >
          <option value="">{t('Select task')}</option>
          {(tasks.data?.tasks ?? []).map(item => (
            <option key={item.task_id} value={item.task_id}>
              {item.task_id} — {item.state ?? 'unknown'}
            </option>
          ))}
        </select>

        <select
          aria-label={t('Attempt')}
          className={selectClass}
          disabled={!task || attempts === 0}
          value={attempts ? (requestedAttempt === 0 ? 0 : attempt) : ''}
          onChange={event => setAttempt(Number(event.target.value))}
        >
          {attempts === 0 && (
            <option value="">{t('Attempt')}</option>
          )}
          {attempts > 0 && (
            <option value={0}>
              {t('Latest attempt')} ({attempts})
            </option>
          )}
          {Array.from({ length: attempts }, (_, index) => (
            <option key={index + 1} value={index + 1}>
              {t('Attempt')} {index + 1}
            </option>
          ))}
        </select>
      </div>

      {job && tasks.isLoading && (
        <p>{t('Loading')}</p>
      )}

      {job && tasks.isError && (
        <QueryState
          state="error"
          onRetry={() => void tasks.refetch()}
        />
      )}

      {tasks.data?.truncated && (
        <p className="text-warning">
          {t('Task list is incomplete')}
        </p>
      )}

      {task && attempts === 0 && (
        <p className="text-muted-foreground">
          {t('No task attempts available')}
        </p>
      )}

      {task && attempts > 0 && (
        <>
          <button
            type="button"
            disabled={logs.isFetching}
            onClick={refreshLogs}
            className="rounded-md border px-3 py-1.5 hover:bg-muted disabled:opacity-50"
          >
            {t('Refresh logs')}
          </button>

          {logs.isLoading && <p>{t('Loading')}</p>}

          {logs.isError && (
            <QueryState
              state="error"
              onRetry={() => void logs.refetch()}
            />
          )}

          {logs.data && (
            <div className="space-y-1 rounded-md border bg-muted/30 p-3 font-mono">
              {events.length === 0 && (
                <p className="text-muted-foreground">
                  {t('No matching technical events')}
                </p>
              )}

              {events.map((event, index) => (
                <div
                  key={index}
                  className="flex gap-3 break-words py-0.5"
                >
                  <span className={
                    event.level === 'ERROR' || event.level === 'CRITICAL'
                      ? 'text-destructive'
                      : event.level === 'WARN'
                        ? 'text-warning'
                        : 'text-success'
                  }>
                    [{event.level}]
                  </span>
                  <span>{t(event.message)}</span>
                </div>
              ))}

              <p className="pt-2 text-muted-foreground">
                {t('Loaded events')}: {events.length}
              </p>

              {logs.hasNextPage && (
                <div ref={logEnd} className="min-h-px">
                  {logs.isFetchingNextPage && (
                    <p className="py-2 text-muted-foreground">
                      {t('Loading')}
                    </p>
                  )}
                </div>
              )}
            </div>
          )}
        </>
      )}
    </div>
  )
}

export function ResourcesView() {
  const { t } = useTranslation()
  const query = useSystemResources()

  if (!query.data) {
    return (
      <QueryState
        state={query.isError ? 'error' : 'loading'}
        onRetry={() => void query.refetch()}
      />
    )
  }

  return (
    <div className="space-y-3">
      <p className="text-muted-foreground">
        {t('Last collected')}: {formatTime(query.data.collected_at)}
      </p>

      {query.isError && (
        <p className="text-warning">
          {t('Resource metrics may be stale')}
        </p>
      )}

      <div className="grid gap-3 lg:grid-cols-2">
        <HostCard name="Compute CI" host={query.data.host} />
        <HostCard name="ASUS" host={query.data.remote_host} />
      </div>

      <SparkCard spark={query.data.spark} />
    </div>
  )
}
