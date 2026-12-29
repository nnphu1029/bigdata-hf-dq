import { ViewLogsButton } from './ViewLogsButton'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { z } from 'zod'
import { api } from '@/api/client'
import { StateIcon } from './PipelineJobMonitor'

const schema = z.object({
  dag_id: z.string(),
  run_id: z.string(),
  tasks: z.array(z.object({
    task_id: z.string(),
    state: z.string(),
    duration_seconds: z.number().nullable(),
  })),
})

export function LiveTaskProgress({
  dagId, runId, active,
}: {
  dagId: string
  runId: string
  active: boolean
}) {
  const { t } = useTranslation()

  const query = useQuery({
    queryKey: ['task-progress', dagId, runId, active],
    queryFn: async ({ signal }) => {
      const result = schema.parse(await api.get<unknown>(
        `/pipelines/${encodeURIComponent(dagId)}/${encodeURIComponent(runId)}/task-progress`,
        signal,
      ))

      if (result.dag_id !== dagId || result.run_id !== runId) {
        throw new Error('Task identity mismatch')
      }

      return result
    },
    enabled: Boolean(runId),
    staleTime: active ? 4000 : 300000,
    refetchInterval: q => !active
      ? false
      : q.state.status === 'error' ? 30000 : 5000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: active,
    retry: false,
  })

  const tasks = query.data?.tasks ?? []
  const completed = tasks.filter(x => x.state === 'success').length
  const percent = tasks.length
    ? Math.round(completed / tasks.length * 100)
    : 0

  return (
    <div className="mt-4 space-y-3">
      <div className="flex justify-end">
        <ViewLogsButton dagId={dagId} runId={runId} />
      </div>
      {query.isError && (
        <p className="text-xs text-amber-600">
          {t('Task status unavailable')}
        </p>
      )}

      {query.isPending && (
        <p className="text-sm text-muted-foreground">
          {t('Loading task status')}
        </p>
      )}

      {tasks.length > 0 && (
        <>
          <div className="flex justify-between text-xs">
            <span>{t('Completed tasks')}: {completed}/{tasks.length}</span>
            <span>{percent}%</span>
          </div>

          <div className="h-2 overflow-hidden rounded-full bg-muted">
            <div
              className="h-full rounded-full bg-teal-600 transition-all"
              style={{ width: `${percent}%` }}
            />
          </div>

          <div className="divide-y rounded-md border">
            {tasks.map(task => (
              <div key={task.task_id}
                className="flex items-center gap-3 p-3 text-sm">
                <StateIcon state={task.state} expectedSkip={task.state === 'skipped'}/>
                <span className="min-w-0 flex-1 break-all">
                  {t(task.task_id, {
                    defaultValue: task.task_id.replaceAll('_', ' '),
                  })}
                </span>
                <span className="text-xs">{t(task.state)}</span>
                <span className="text-xs text-muted-foreground">
                  {task.duration_seconds == null
                    ? '—'
                    : `${task.duration_seconds.toFixed(1)}s`}
                </span>
                <ViewLogsButton
                  dagId={dagId}
                  runId={runId}
                  taskId={task.task_id}
                />
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  )
}
