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
} from '@/api/hooks/use-data-quality'
import { DQResultsWorkspace } from './DQResultsWorkspace'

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

  const correctionParams = new URLSearchParams(batchParams)

  if (id && verifiedResult) {
    correctionParams.set('approval', id.approval_id)
    correctionParams.set('attempt', id.attempt_id)
    correctionParams.set('partial', String(id.allow_partial))
    correctionParams.set('dq', verifiedResult.dq_run_id)
  }

  return (
    <div className="space-y-4">
      <section className="rounded-lg border bg-card p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="font-semibold">{t('Silver input')}</h2>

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

        {id && (
          <div className="mt-4 space-y-2 text-sm">
            <p>{t('Approval ID')}: <code>{id.approval_id}</code></p>
            <p>{t('Attempt ID')}: <code>{id.attempt_id}</code></p>

            {input.isPending && <p>{t('Verifying Silver')}</p>}

            {input.isError && (
              <p role="alert" className="text-red-600">
                {t('Silver verification failed')}
              </p>
            )}

            {input.data && !input.isError && (
              <>
                <p className="font-medium text-emerald-600">
                  {t('Silver verified')}
                </p>
                {input.data.partial && (
                  <p className="text-amber-600">
                    {t('Partial Silver publication')}
                    {' · '}
                    {t('Quarantined records')}: {input.data.record_quarantine_count}
                  </p>
                )}
              </>
            )}
          </div>
        )}

        {submit.isError && (
          <p role="alert" className="mt-3 text-sm text-red-600">
            {submit.error.message}
          </p>
        )}
      </section>

      {runId && (
        <section className="rounded-lg border bg-card p-5">
          <h2 className="font-semibold">{t('DQ execution')}</h2>
          <p className="mt-2 break-all font-mono text-xs">{runId}</p>

          <p className="mt-3 text-sm">
            {t('Status')}: {t(state ?? 'unknown')}
          </p>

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
        </section>
      )}

      {verifiedResult && (
        <>
          <DQResultsWorkspace
            key={verifiedResult.dq_run_id}
            manifest={verifiedResult}
          />

          <div className="flex justify-end">
            <Link
              className={buttonClass}
              to={`/correction?${correctionParams}`}
            >
              {t('Continue to Correction')}
            </Link>
          </div>
        </>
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
      description="B3 · Rule-based, statistical and ML validation."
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
