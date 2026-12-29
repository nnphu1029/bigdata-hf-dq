import { ViewLogsButton } from './ViewLogsButton'
import { useTranslation } from 'react-i18next'
import {
  CheckCircle2, Circle, LoaderCircle,
  AlertCircle, SkipForward, Clock,
} from 'lucide-react'
import type { PipelineStatus } from '../../api/services/ingestion'
import { formatDate } from '../utils/format'

interface Props {
  status: PipelineStatus
}

export function StateIcon({
  state,
  expectedSkip = false,
}: {
  state: string
  expectedSkip?: boolean
}) {
  if (state === 'success') {
    return <CheckCircle2 size={19} className="text-success" />
  }

  if (state === 'running' || state === 'retrying') {
    return <LoaderCircle size={19} className="animate-spin text-info" />
  }

  if (state === 'skipped' && expectedSkip) {
    return <SkipForward size={19} className="text-muted-foreground" />
  }

  if (['failed', 'blocked', 'skipped'].includes(state)) {
    return <AlertCircle size={19} className="text-error" />
  }

  return <Circle size={19} className="text-muted-foreground" />
}

function duration(value?: number | null) {
  if (value == null) return '—'
  if (value < 60) return `${value.toFixed(1)}s`

  return `${Math.floor(value / 60)}m ${Math.floor(value % 60)}s`
}

export function PipelineJobMonitor({ status }: Props) {
  const { t } = useTranslation()
  const progress = status.progress

  return (
    <div className="mt-5 space-y-5 border-t pt-5">
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {[
          ['Completed tasks', `${progress.completed_tasks}/${progress.required_tasks}`],
          ['Failed tasks', progress.failed_tasks],
          ['Unexpected skips', progress.unexpected_skipped_tasks ?? 0],
          ['Execution time', duration(status.duration_seconds)],
        ].map(([label, value]) => (
          <div key={t(String(label))} className="rounded-md border bg-muted/20 p-4">
            <p className="text-xs text-muted-foreground">{t(String(label))}</p>
            <p className="mt-2 text-xl font-semibold tabular-nums">
              {value}
            </p>
          </div>
        ))}
      </div>

      <div>
        <div className="mb-3 flex items-center justify-between gap-3">
          <h3 className="font-semibold">{t("Execution timeline")}</h3>
          <ViewLogsButton dagId={status.dag_id} runId={status.run_id} />
        </div>

        <div className="divide-y rounded-lg border">
          {status.tasks.map(task => (
            <div
              key={task.task_id}
              className="flex flex-wrap items-center gap-4 p-4"
            >
              <StateIcon
                state={task.state}
                expectedSkip={task.expected_skip}
              />

              <div className="min-w-0 flex-1">
                <p className="break-all font-medium">
                  {t(task.task_id, { defaultValue: task.task_id.replaceAll('_', ' ') })}
                </p>

                <p className="mt-1 text-xs text-muted-foreground">
                  {task.required ? t("Required task") : t("Optional task")}
                  {task.expected_skip ? ' · ' + t('Expected skip') : ''}
                  {task.try_number != null
                    ? ' · ' + t('Attempt {{count}}', { count: task.try_number })
                    : ''}
                </p>
              </div>

              <span className="text-xs capitalize">
                {t(task.state)}
              </span>

              <span className="w-20 text-right font-mono text-xs text-muted-foreground">
                {duration(task.duration_seconds)}
              </span>
              <ViewLogsButton
                dagId={status.dag_id}
                runId={status.run_id}
                taskId={task.task_id}
              />
            </div>
          ))}
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-4 text-xs text-muted-foreground">
        <span className="flex items-center gap-2">
          <Clock size={14} />
          {t("Queue time:")} {duration(status.queue_duration_seconds)}
        </span>

        <span>
          {t("Last observed:")} {formatDate(status.observed_at)}
        </span>
      </div>

      {status.terminal && (
        <div
          role="status"
          className={`rounded-md border p-4 text-sm ${
            status.state === 'success'
              ? 'bg-success/5 text-success'
              : 'bg-error/5 text-error'
          }`}
        >
          {status.state === 'success'
            ? t("Pipeline completed successfully.")
            : t('Pipeline ended with state: {{state}}.', { state: t(status.state) })}
        </div>
      )}
    </div>
  )
}
