import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { RefreshCw, Wrench, ShieldCheck, Play, History } from 'lucide-react'

import { PipelineWorkspace } from '@/shared/components/PipelineWorkspace'
import { LiveTaskProgress } from '@/shared/components/LiveTaskProgress'
import { useActiveBatch } from '@/shared/hooks/use-active-batch'
import { formatNumber } from '@/shared/utils/format'
import { CorrectionReviewWorkspace } from './CorrectionReviewWorkspace'
import { CorrectionExecutionWorkspace } from './CorrectionExecutionWorkspace'

import {
  useDQHistory,
  useDQManifest,
  useDQInput,
} from '@/api/hooks/use-data-quality'

import {
  useCorrectionHistory,
  useCorrectionStatus,
  useCorrectionPublication,
  useSubmitCorrection,
} from '@/api/hooks/use-correction'

import {
  correctionIdentitySchema,
} from '@/api/services/correction'

const primaryButton =
  'inline-flex items-center justify-center gap-2 rounded-md ' +
  'bg-primary px-4 py-2 text-sm font-medium ' +
  'text-primary-foreground disabled:opacity-40'

const secondaryButton =
  'inline-flex items-center justify-center gap-2 rounded-md ' +
  'border px-3 py-2 text-sm hover:bg-muted disabled:opacity-40'



type CorrectionPanel = 'input' | 'review' | 'execution' | 'history'

function Workspace({ source, batchId }: {
  source: string
  batchId: string
}) {
  const { t } = useTranslation()
  const [params] = useSearchParams()
  const queryClient = useQueryClient()

  const history = useCorrectionHistory(source, batchId)
  const dqHistory = useDQHistory(source, batchId)
  const submit = useSubmitCorrection()

  const [selectedDQ, setSelectedDQ] = useState(
    params.get('dq') ?? '',
  )
  const [selectedCorrection, setSelectedCorrection] = useState('')
  const [submittedRun, setSubmittedRun] = useState('')
  const [lifecycleLocked, setLifecycleLocked] = useState(true)

  const [selectedPanel, setSelectedPanel] = useState<{
    runId: string
    panel: CorrectionPanel
  } | null>(null)


  const requestKey = useRef<{
    fingerprint: string
    key: string
  } | null>(null)

  const dqRuns = (dqHistory.data?.executions ?? [])
    .filter(run => run.state === 'success')

  const activeDQ =
    history.data?.active_registered[0]?.dq_run_id
    ?? history.data?.active_executions[0]?.dq_run_id

  const requestedDQ = activeDQ ?? selectedDQ

  const dqRun = requestedDQ
    ? dqRuns.find(run => run.dq_run_id === requestedDQ)
    : dqRuns[0]

  const input = useDQInput(dqRun ?? null)

  const dqManifest = useDQManifest(
    dqRun ?? null,
    dqRun?.dq_run_id ?? '',
  )

  const verifiedDQ = Boolean(
    dqManifest.data && input.data
    && !dqManifest.isError && !input.isError
    && dqManifest.data.publication_sha256
      === input.data.publication_sha256,
  )

  const activeRegistered = history.data?.active_registered ?? []
  const activeExecutions = history.data?.active_executions ?? []
  const registered = history.data?.registered ?? []

  const conflict = activeRegistered.length > 1
    || activeExecutions.length > 1
    || Boolean(
      activeRegistered[0] && activeExecutions[0]
      && activeRegistered[0].correction_run_id
        !== activeExecutions[0].correction_run_id
    )

  const selectedRegistered = !conflict
    ? activeRegistered[0]
      ?? registered.find(
        run => run.correction_run_id === selectedCorrection,
      )
      ?? registered[0]
      ?? null
    : null

  const panelRunId = selectedRegistered?.correction_run_id ?? ''

  const defaultPanel: CorrectionPanel = !selectedRegistered
    ? 'input'
    : selectedRegistered.status === 'OPEN'
      ? 'review'
      : 'execution'

  const panel = selectedPanel?.runId === panelRunId
    ? selectedPanel.panel
    : defaultPanel

  const panels = [
    { id: 'input', icon: Wrench, title: 'Correction proposals',
      description: 'Select a verified DQ publication.' },
    { id: 'review', icon: ShieldCheck, title: 'Human review',
      description: 'Review evidence and approve proposals.' },
    { id: 'execution', icon: Play, title: 'Execution and results',
      description: 'Apply, recheck, rollback or continue.' },
    { id: 'history', icon: History, title: 'Correction history',
      description: 'View previous correction sessions.' },
  ] as const

  const airflowRunId = activeExecutions[0]?.run_id
    || submittedRun
    || history.data?.executions.find(
      run => run.correction_run_id
        === selectedRegistered?.correction_run_id,
    )?.run_id
    || ''

  const status = useCorrectionStatus(airflowRunId)
  const statusMatches = !status.data || (
    status.data.conf.source === source
    && status.data.conf.batch_id === batchId
  )

  const state = statusMatches
    ? status.data?.state
    : undefined

  const terminal = state === 'success' || state === 'failed'

  const busy = Boolean(
    activeExecutions.length
    || (airflowRunId && !terminal)
    || submit.isPending,
  )

  const publication = useCorrectionPublication(selectedRegistered)

  const canRun = Boolean(
    dqRun && verifiedDQ
    && history.isSuccess && !history.isFetching
    && !history.isError
    && !dqHistory.isError
    && !status.isError
    && statusMatches
    && activeRegistered.length === 0
    && !conflict
    && !busy,
  )

  useEffect(() => {
    if (terminal) {
      void queryClient.invalidateQueries({
        queryKey: ['correction', 'history', source, batchId],
      })
    }
  }, [terminal, airflowRunId, queryClient, source, batchId])

  async function execute() {
    if (!dqRun || !canRun) return

    const identity = correctionIdentitySchema.parse(dqRun)
    const fingerprint = JSON.stringify(identity)

    if (requestKey.current?.fingerprint !== fingerprint) {
      requestKey.current = {
        fingerprint,
        key: crypto.randomUUID(),
      }
    }

    try {
      const result = await submit.mutateAsync({
        identity,
        key: requestKey.current.key,
      })

      setSubmittedRun(result.run_id)
      setSelectedCorrection('')
      requestKey.current = null

      await queryClient.invalidateQueries({
        queryKey: ['correction', 'history', source, batchId],
      })
    } catch {
      // Retain the key for retry after an uncertain submission.
    }
  }

  const batchParams = new URLSearchParams({
    source,
    batch: batchId,
  })

  return (
    <div className="space-y-4">

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {panels.map(item => (
          <button
            key={item.id}
            type="button"
            aria-pressed={panel === item.id}
            disabled={
              !selectedRegistered
              && (item.id === 'review' || item.id === 'execution')
            }
            onClick={() => setSelectedPanel({
              runId: panelRunId,
              panel: item.id,
            })}
            className={
              'rounded-lg border bg-card p-5 text-left transition-colors ' +
              'disabled:opacity-40 disabled:cursor-not-allowed ' +
              (panel === item.id
                ? 'border-primary ring-1 ring-primary'
                : 'hover:border-primary/60')
            }
          >
            <item.icon className="mb-3 size-6 text-primary"/>
            <p className="font-semibold">{t(item.title)}</p>
            <p className="mt-2 text-sm text-muted-foreground">
              {t(item.description)}
            </p>
          </button>
        ))}
      </div>

      <div hidden={panel !== 'input'} className="space-y-4">
        <section className="rounded-lg border bg-card p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="font-semibold">
                {t('Correction input')}
              </h2>
              <p className="mt-1 text-sm text-muted-foreground">
                {t('Select a verified DQ publication.')}
              </p>
            </div>

            <button
              className={primaryButton}
              disabled={!canRun}
              onClick={() => void execute()}
            >
              <Wrench className="size-4"/>
              {t(submit.isPending
                ? 'Submitting'
                : 'Generate correction proposals')}
            </button>
          </div>

          <div className="mt-4 space-y-3 text-sm">
            <label className="block font-medium" htmlFor="dq-input">
              {t('DQ publication')}
            </label>

            <select
              id="dq-input"
              className="w-full rounded-md border bg-background p-3"
              value={activeDQ ?? dqRun?.dq_run_id ?? ''}
              disabled={busy || activeRegistered.length > 0}
              onChange={event => {
                setSelectedDQ(event.target.value)
                requestKey.current = null
              }}
            >
              <option value="">
                {t('Select a DQ publication')}
              </option>

              {activeDQ && !dqRuns.some(
                  run => run.dq_run_id === activeDQ,
                ) && (
                  <option value={activeDQ}>
                    {activeDQ} · {t('Lifecycle DQ publication')}
                  </option>
                )}
                {dqRuns.map(run => (
                <option key={run.run_id} value={run.dq_run_id}>
                  {run.dq_run_id} · {run.start_date ?? '—'}
                </option>
              ))}
            </select>

            {dqHistory.isError && (
              <p role="alert" className="text-red-600">
                {t('Execution history unavailable')}
              </p>
            )}

            {!dqRun && !activeDQ && dqHistory.isSuccess && (
              <Link
                className="text-primary underline"
                to={`/quality?${batchParams}`}
              >
                {t('Return to Data Quality')}
              </Link>
            )}

            {dqRun && verifiedDQ && (
              <div className="grid gap-3 sm:grid-cols-3">
                <div className="rounded-md border p-3">
                  <p className="text-xs text-muted-foreground">
                    {t('Status')}
                  </p>
                  <p className="mt-1 font-medium text-emerald-600">
                    {t('DQ publication verified')}
                  </p>
                </div>

                <div className="rounded-md border p-3">
                  <p className="text-xs text-muted-foreground">
                    {t('Total findings')}
                  </p>
                  <p className="mt-1 font-semibold">
                    {formatNumber(
                      dqManifest.data?.summary.total_issues ?? 0,
                    )}
                  </p>
                </div>

                <div className="rounded-md border p-3">
                  <p className="text-xs text-muted-foreground">
                    {t('DQ score')}
                  </p>
                  <p className="mt-1 font-semibold">
                    {formatNumber(
                      dqManifest.data?.summary.dq_score_pct ?? 0,
                    )}%
                  </p>
                </div>
              </div>
            )}

            {dqRun && !verifiedDQ && (
              <p>
                {t(input.isError || dqManifest.isError
                  ? 'DQ publication verification failed'
                  : 'Verifying DQ publication')}
              </p>
            )}

            {activeRegistered.length > 0 && (
              <p className="text-amber-600">
                {t('An active correction session already exists.')}
              </p>
            )}

            {conflict && (
              <p role="alert" className="text-red-600">
                {t('Correction execution conflict detected.')}
              </p>
            )}

            {submit.isError && (
              <p role="alert" className="text-red-600">
                {submit.error.message}
              </p>
            )}
          </div>
        </section>

        <section className="rounded-lg border bg-card p-5">
          <div className="flex items-center justify-between gap-3">
            <h2 className="font-semibold">
              {t('Correction execution')}
            </h2>

            <button
              className={secondaryButton}
              disabled={history.isFetching}
              onClick={() => void history.refetch()}
            >
              <RefreshCw className="size-4"/>
              {t('Refresh')}
            </button>
          </div>

          {history.isError && (
            <p role="alert" className="mt-3 text-sm text-red-600">
              {t('Execution history unavailable')}
            </p>
          )}

          {airflowRunId && (
            <div className="mt-3 space-y-2 text-sm">
              <p className="break-all font-mono text-xs">
                {airflowRunId}
              </p>

              <p>
                {t('Status')}: {t(state ?? 'unknown')}
              </p>
            </div>
          )}

          {airflowRunId && statusMatches && (
            <LiveTaskProgress
              dagId="medharmoniq_correction_proposal_pipeline"
              runId={airflowRunId}
              active={!terminal}
            />
          )}

          {status.isError && (
            <p role="alert" className="mt-3 text-sm text-red-600">
              {t('Execution status unavailable')}
            </p>
          )}

          {selectedRegistered && (
            <div className="mt-4 space-y-2 text-sm">
              <p>
                {t('Correction run ID')}:
                <code className="ml-2 break-all">
                  {selectedRegistered.correction_run_id}
                </code>
              </p>

              <p>
                {t('Review status')}: {selectedRegistered.status}
              </p>
            </div>
          )}

          {!airflowRunId && !selectedRegistered && history.isSuccess && (
            <p className="mt-3 text-sm text-muted-foreground">
              {t('No correction session found.')}
            </p>
          )}
        </section>



      </div>      {selectedRegistered && !publication.isSuccess && (
        <section className="rounded-lg border bg-card p-5">
          <p className="text-sm">
            {t(publication.isError
              ? 'Correction publication verification failed'
              : 'Verifying correction publication')}
          </p>

          {publication.isError && (
            <button
              className={secondaryButton}
              onClick={() => void publication.refetch()}
            >
              {t('Retry')}
            </button>
          )}
        </section>
      )}

      {publication.isSuccess && (
        <div hidden={panel !== 'review'} className="space-y-4">
          <CorrectionReviewWorkspace
            key={`review:${publication.data.correction_run_id}`}
            publication={publication.data}
            enabled={
              !busy && !conflict && !history.isError
              && !lifecycleLocked
              && activeRegistered[0]?.correction_run_id
                === publication.data.correction_run_id
            }
          />
        </div>
      )}


      {publication.isSuccess && (
        <div hidden={panel !== 'execution'} className="space-y-4">
          <CorrectionExecutionWorkspace
            key={`execution:${publication.data.correction_run_id}`}
            publication={publication.data}
            allowPartial={publication.data.allow_partial}
            onLockChange={setLifecycleLocked}
          />
        </div>
      )}

      <div hidden={panel !== 'history'} className="space-y-4">
        <section className="rounded-lg border bg-card p-5">
          <h2 className="font-semibold">
            {t('Correction history')}
          </h2>

          <div className="mt-3 max-h-80 overflow-auto">
            {registered.map(run => (
              <button
                key={run.correction_run_id}
                className="flex w-full flex-wrap items-center justify-between gap-3 border-b p-3 text-left text-sm hover:bg-muted/30 disabled:opacity-50"
                disabled={busy || activeRegistered.length > 0}
                onClick={() => {
                  setSelectedCorrection(run.correction_run_id)
                  setSubmittedRun('')
                          }}
              >
                <code>{run.correction_run_id.slice(0, 12)}</code>
                <span>{run.status}</span>
                <span>{run.created_at}</span>
              </button>
            ))}
          </div>
        </section>
      </div>
    </div>
  )
}

export default function Page() {
  const { activeBatch } = useActiveBatch()

  return (
    <PipelineWorkspace
      title="Correction"
      description="B4 · Correction proposals, review and execution."
    >
      {activeBatch && (
        <Workspace
          key={`${activeBatch.source}:${activeBatch.batchId}`}
          source={activeBatch.source}
          batchId={activeBatch.batchId}
        />
      )}
    </PipelineWorkspace>
  )
}
