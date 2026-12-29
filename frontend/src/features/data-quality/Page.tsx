import { LiveTaskProgress } from '@/shared/components/LiveTaskProgress'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { PipelineWorkspace } from '@/shared/components/PipelineWorkspace'
import { useActiveBatch } from '@/shared/hooks/use-active-batch'
import {
  identitySchema,
  sameSnapshot,
  type DQIdentity,
} from '@/api/services/data-quality'
import {
  useDQInput,
  useDQHistory,
  useSubmitDQ,
  useDQStatus,
  useDQManifest,
  useCurrentDQRevision,
  useDQRevisionManifest,
} from '@/api/hooks/use-data-quality'
import { DQResultsWorkspace } from './DQResultsWorkspace'
import { CorrectionWorkspace } from '../correction/Page'
import { GoldReleaseButton } from '../gold/GoldReleaseButton'

const buttonClass =
  'rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground disabled:opacity-50'

function Workspace({ source, batchId }: {
  source: string
  batchId: string
}) {
  const { t } = useTranslation()
  const [params] = useSearchParams()
  const queryClient = useQueryClient()

  const history = useDQHistory(source, batchId)
  const submit = useSubmitDQ()

  const [selectedRun, setSelectedRun] = useState('')
  const [submittedRun, setSubmittedRun] = useState('')
  const requestKey = useRef<{ fingerprint: string; key: string } | null>(null)

  const requested = identitySchema.safeParse({
    source,
    batch_id: batchId,
    approval_id: params.get('approval'),
    attempt_id: params.get('attempt'),
    allow_partial: params.get('partial') === 'true',
  })

  const active = history.data?.active ?? []

  const historicalRun =
    history.data?.executions.find(r => r.run_id === selectedRun)

  const recovered = active[0] ?? historicalRun
    ?? history.data?.latest ?? null

  const id: DQIdentity | null =
    active[0] ?? historicalRun
    ?? (requested.success ? requested.data : recovered)

  const matchingRun = id
    ? history.data?.executions.find(r => sameSnapshot(r, id))
    : undefined

  const runId = active[0]?.run_id
    || submittedRun
    || historicalRun?.run_id
    || matchingRun?.run_id
    || ''

  const input = useDQInput(id)
  const status = useDQStatus(runId)

  const statusMatches = Boolean(
    id && status.data && sameSnapshot(id, status.data.conf),
  )

  const state = statusMatches ? status.data?.state : undefined

  const manifest = useDQManifest(
    id,
    state === 'success' ? status.data?.dq_run_id ?? '' : '',
  )

  const verifiedResult = manifest.data
    && input.data
    && manifest.data.publication_sha256 === input.data.publication_sha256
    ? manifest.data : null

  const current = useCurrentDQRevision(
    source, batchId, Boolean(verifiedResult),
  )

  const pointer = current.data?.status === 'VERIFIED'
    ? current.data : null

  const revision = useDQRevisionManifest(
    id,
    pointer?.dq_run_id ?? '',
    pointer?.manifest_sha256 ?? '',
  )

  const currentResult = current.isSuccess
    ? pointer
      ? revision.isSuccess
        ? revision.data.manifest : null
      : current.data.status === 'NO_REVIEW'
        ? verifiedResult : null
    : null

  const currentSha = pointer
    ? revision.data?.manifest_sha256
    : undefined

  const busy = Boolean(
    runId && (
      !statusMatches
      || (state !== 'success' && state !== 'failed')
    ),
  )

  const canRun = Boolean(
    id && input.data && !input.isError
    && history.isSuccess && !history.isFetching
    && !history.isError && active.length === 0
    && !busy && !status.isError && !submit.isPending,
  )

  async function execute() {
    if (!id || !canRun) return

    const body = identitySchema.parse(id)
    const fingerprint = JSON.stringify(body)

    if (requestKey.current?.fingerprint !== fingerprint) {
      requestKey.current = {
        fingerprint,
        key: crypto.randomUUID(),
      }
    }

    try {
      const result = await submit.mutateAsync({
        id: body,
        key: requestKey.current.key,
      })

      setSubmittedRun(result.run_id)
      setSelectedRun('')
      requestKey.current = null

      await queryClient.invalidateQueries({
        queryKey: ['dq', 'history', source, batchId],
      })
    } catch {
      // Keep the idempotency key for an explicit retry.
    }
  }

  const batchParams = new URLSearchParams({
    source, batch: batchId,
  })

  return (
    <div className="space-y-3">
      <section className="rounded-lg border bg-card px-3 py-2">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-3 text-xs">
            <span className="font-medium text-muted-foreground">
              {source} · {batchId.slice(0, 12)}
            </span>

            {id && input.isPending && (
              <span>{t('Verifying Silver')}</span>
            )}

            {id && input.data && !input.isError && (
              <span className="font-medium text-success">
                ● {t('Silver verified')}
              </span>
            )}

            {id && (
              <details className="relative">
                <summary className="cursor-pointer text-muted-foreground hover:text-foreground">
                  {t('Details')}
                </summary>
                <div className="absolute left-0 top-full z-30 mt-2 w-max max-w-[85vw] space-y-2 rounded-lg border bg-popover p-3 text-popover-foreground shadow-lg">
                  <p className="break-all">
                    {t('Approval ID')}: <code>{id.approval_id}</code>
                  </p>
                  <p className="break-all">
                    {t('Attempt ID')}: <code>{id.attempt_id}</code>
                  </p>
                  {verifiedResult && (
                    <p className="break-all">
                      DQ Run ID: <code>{verifiedResult.dq_run_id}</code>
                    </p>
                  )}
                </div>
              </details>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
          <button
            className={buttonClass}
            disabled={!canRun}
            onClick={() => void execute()}
          >
            {t(submit.isPending
              ? 'Submitting'
              : state === 'failed'
                ? 'Retry'
                : 'Run Data Quality')}
          </button>

          <GoldReleaseButton source={source} batchId={batchId} />
          </div>
        </div>

        {history.isPending && <p>{t('Loading execution history')}</p>}

        {history.isError && (
          <p role="alert" className="mt-3 text-sm text-red-600">
            {t('Execution history unavailable')}
          </p>
        )}

        {active.length > 1 && (
          <p role="alert" className="mt-3 text-sm text-amber-600">
            {t('Multiple active executions detected')}
          </p>
        )}

        {!id && history.isSuccess && (
          <div className="mt-4 space-y-2 text-sm">
            <p>{t('Select a published Silver snapshot in Harmonization.')}</p>
            <Link
              className="text-primary underline"
              to={`/harmonization?${batchParams}`}
            >
              {t('Harmonization')}
            </Link>
          </div>
        )}

        {id && input.isError && (
          <p role="alert" className="mt-2 text-xs text-destructive">
            {t('Silver verification failed')}
          </p>
        )}

        {id && input.data && !input.isError && input.data.partial && (
          <p className="mt-2 text-xs text-warning">
            {t('Partial Silver publication')}
            {' · '}
            {t('Quarantined records')}: {input.data.record_quarantine_count}
          </p>
        )}

        {submit.isError && (
          <p role="alert" className="mt-3 text-sm text-red-600">
            {submit.error.message}
          </p>
        )}
      </section>

      {!currentResult && verifiedResult && (
        <section
          role="status"
          className="rounded-lg border bg-card p-3 text-sm"
        >
          {current.isError || revision.isError
            ? 'DQ revision verification failed. Showing verified baseline.'
            : 'Synchronizing DQ revision. Showing verified baseline.'}
        </section>
      )}

      {(currentResult ?? verifiedResult) && (
        <DQResultsWorkspace
          manifest={(currentResult ?? verifiedResult)!}
          expectedManifestSha={
            currentResult ? currentSha : undefined
          }
        />
      )}

      {runId && (
        <details
          key={busy || state === 'failed' || status.isError
            || (state === 'success' && !verifiedResult)
            ? 'dq-expanded' : 'dq-compact'}
          open={busy || state === 'failed' || status.isError
            || (state === 'success' && !verifiedResult)}
          className="rounded-md border bg-card px-3 py-1 text-xs"
        >
          <summary className="cursor-pointer py-0.5 font-medium">
            <span>{t('DQ execution')} · </span>
            <span className={
              state === 'success'
                ? 'text-emerald-500'
                : state === 'failed'
                  ? 'text-red-500'
                  : 'text-muted-foreground'
            }>
              {t(state ?? 'unknown')}
            </span>
          </summary>
          <p className="mt-2 break-all font-mono text-xs">{runId}</p>



          {statusMatches && (
            <LiveTaskProgress
              dagId="medharmoniq_data_quality_pipeline"
              runId={runId}
              active={busy}
            />
          )}

          {status.isError && (
            <p role="alert" className="mt-2 text-sm text-red-600">
              {t('Execution status unavailable')}
            </p>
          )}

          {state === 'success' && !verifiedResult && (
            <p className="mt-2 text-sm">
              {t(manifest.isError
                ? 'DQ publication verification failed'
                : 'Verifying DQ publication')}
            </p>
          )}
        </details>
      )}

      {verifiedResult && (
        <CorrectionWorkspace
          key={verifiedResult.dq_run_id}
          source={source}
          batchId={batchId}
          initialDQ={verifiedResult.dq_run_id}
        />
      )}

      <section className="rounded-lg border bg-card p-5">
        <h2 className="font-semibold">{t('Execution history')}</h2>

        <div className="mt-3 max-h-80 overflow-auto">
          {(history.data?.executions ?? []).map(run => (
            <button
              key={run.run_id}
              disabled={busy || active.length > 0 || submit.isPending}
              onClick={() => {
                setSelectedRun(run.run_id)
                setSubmittedRun('')
                requestKey.current = null
              }}
              className="flex w-full items-center justify-between gap-3 border-b py-3 text-left text-sm disabled:opacity-60"
            >
              <code>{run.dq_run_id.slice(0, 12)}</code>
              <span>{t(run.state)}</span>
              <span>{run.start_date ?? '—'}</span>
            </button>
          ))}
        </div>
      </section>
    </div>
  )
}

export default function Page() {
  const { activeBatch } = useActiveBatch()

  return (
    <PipelineWorkspace
      title="Data Quality"
      showStages={false}
      description="Data quality, correction and governed publication."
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
