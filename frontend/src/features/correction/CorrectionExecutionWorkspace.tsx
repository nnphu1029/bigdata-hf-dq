import { LiveTaskProgress } from '@/shared/components/LiveTaskProgress'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Play, RefreshCw } from 'lucide-react'

import type { CorrectionPublication } from '@/api/services/correction'

import {
  getLifecycleState,
  canStartExecution,
  executeCorrection,
  getCorrectionComparison,
  submitLifecycleAction,
} from '@/api/services/correction-lifecycle'

import { formatNumber } from '@/shared/utils/format'

const primaryButton =
  'inline-flex items-center gap-2 rounded-md bg-primary ' +
  'px-4 py-2 text-sm font-medium text-primary-foreground ' +
  'disabled:opacity-40'

const secondaryButton =
  'inline-flex items-center gap-2 rounded-md border ' +
  'px-3 py-2 text-sm hover:bg-muted disabled:opacity-40'

export function CorrectionExecutionWorkspace({
  publication,
  allowPartial,
  onLockChange,
  onSuccessorSubmitted,
}: {
  publication: CorrectionPublication
  allowPartial: boolean | null
  onLockChange: (locked: boolean) => void
  onSuccessorSubmitted: (runId: string) => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()

  const runId = publication.correction_run_id

  const [confirmed, setConfirmed] = useState(false)
  const [requested, setRequested] = useState(false)
  const [action, setAction] =
    useState<'rollback' | 'successor' | null>(null)
  const [reviewer, setReviewer] = useState('')
  const [reason, setReason] = useState('')
  const [actionConfirmed, setActionConfirmed] = useState(false)
  const [rollbackOpen, setRollbackOpen] = useState(false)

  const lifecycle = useQuery({
    queryKey: ['correction', 'lifecycle', runId],
    queryFn: ({ signal }) =>
      getLifecycleState(runId, signal),
    staleTime: 3000,
    refetchInterval: query => {
      const data = query.state.data

      if (query.state.status === 'error') {
        return 10000
      }

      if (
        data?.active_attempts.length
        || (requested && !data?.attempts.length)
      ) {
        return 5000
      }

      return 15000
    },
    refetchOnWindowFocus: true,
    refetchIntervalInBackground: false,
  })

  const identityMatches = Boolean(
    lifecycle.data
    && lifecycle.data.correction_run.source === publication.source
    && lifecycle.data.correction_run.batch_id === publication.batch_id
    && lifecycle.data.correction_run.dq_run_id === publication.dq_run_id,
  )

  const data = identityMatches ? lifecycle.data : undefined

  const execution = data?.execution
  const recheck = data?.recheck
  const rollback = data?.rollback

  const active = data?.active_attempts[0]
  const latest = active ?? data?.attempts[0]

  const comparison = useQuery({
    queryKey: [
      'correction', 'comparison',
      execution?.execution_id,
      recheck?.manifest_sha256,
      recheck?.comparison_sha256,
    ],
    queryFn: ({ signal }) =>
      getCorrectionComparison(
        execution!.execution_id,
        recheck!,
        signal,
      ),
    enabled: Boolean(
      execution?.status === 'APPLIED' && recheck,
    ),
    staleTime: 300000,
  })

  const mutation = useMutation({
    mutationFn: () => {
      if (allowPartial === null) {
        throw new Error('Publication policy unavailable')
      }

      return executeCorrection(runId, allowPartial)
    },
    retry: false,
    onSettled: async () => {
      await lifecycle.refetch()
    },
  })

  const lifecycleAction = useMutation({
    mutationFn: (mode: 'rollback' | 'successor') => {
      if (!execution || allowPartial === null) {
        throw new Error('Lifecycle input unavailable')
      }

      return submitLifecycleAction(
        mode,
        execution.execution_id,
        allowPartial,
        reviewer,
        reason,
      )
    },
    retry: false,
    onSuccess: (_result, mode) => {
      if (mode === 'successor') {
        onSuccessorSubmitted(runId)
      }
    },
    onSettled: async () => {
      await lifecycle.refetch()

      await queryClient.invalidateQueries({
        queryKey: [
          'correction', 'history',
          publication.source,
          publication.batch_id,
        ],
      })
    },
  })

  const locked = Boolean(
    lifecycle.isPending
    || lifecycle.isError
    || !identityMatches
    || requested
    || data?.attempts.length
    || data?.execution
    || data?.correction_run.status !== 'OPEN',
  )

  useEffect(() => {
    onLockChange(locked)
  }, [locked, onLockChange])

  useEffect(() => {
    return () => onLockChange(true)
  }, [onLockChange])

  useEffect(() => {
    if (data?.correction_run.status) {
      void queryClient.invalidateQueries({
        queryKey: ['correction', 'review', runId],
      })

      void queryClient.invalidateQueries({
        queryKey: [
          'correction', 'history',
          publication.source,
          publication.batch_id,
        ],
      })
    }
  }, [
    data?.correction_run.status,
    execution?.status,
    rollback?.status,
    runId,
    publication.source,
    publication.batch_id,
    queryClient,
  ])

  useEffect(() => {
    if (!identityMatches) return

    void queryClient.invalidateQueries({
      queryKey: [
        'dq', 'current',
        publication.source,
        publication.batch_id,
      ],
    })
  }, [
    data?.correction_run.status,
    execution?.status,
    recheck?.manifest_sha256,
    rollback?.status,
    identityMatches,
    publication.source,
    publication.batch_id,
    queryClient,
  ])

  const canExecute = Boolean(
    data && canStartExecution(data)
    && lifecycle.isSuccess
    && !lifecycle.isFetching
    && identityMatches
    && !requested
    && !mutation.isPending
    && confirmed
    && allowPartial !== null,
  )

  const running = Boolean(
    active
    || (requested && !latest && !mutation.isError)
  )

  const failed = latest?.state === 'failed'

  const recovered = execution?.status === 'ROLLED_BACK'
    || (
      execution?.status === 'APPLIED'
      && Boolean(recheck)
    )

  const busyExecution = execution?.status === 'PLANNED'
    || execution?.status === 'RUNNING'

  const verified = execution?.status === 'APPLIED'
    && comparison.isSuccess

  const values = comparison.data

  const actionReady = Boolean(
    lifecycle.isSuccess
    && !lifecycle.isFetching
    && identityMatches
    && !active
    && !lifecycleAction.isPending
    && !action
    && allowPartial !== null
    && latest?.state !== 'failed'
  )

  const canRollback = Boolean(
    actionReady
    && verified
    && data?.correction_run.status === 'APPLIED_RECHECK_REQUIRED'
    && !rollback
    && !data?.attempts.some(row => row.mode === 'rollback')
  )

  const canSuccessor = Boolean(
    actionReady
    && !data?.attempts.some(row => row.mode === 'successor')
    && (
      (
        verified
        && data?.correction_run.status === 'APPLIED_RECHECK_REQUIRED'
      ) || (
        execution?.status === 'ROLLED_BACK'
        && rollback?.status === 'VERIFIED'
        && data?.correction_run.status === 'ROLLED_BACK_RECHECK_REQUIRED'
      )
    )
  )

  useEffect(() => {
    if (
      action
      && !lifecycleAction.isPending
      && !lifecycleAction.isError
      && data?.attempts.some(
        row => row.mode === action && row.state === 'success',
      )
    ) {
      setAction(null)
      setActionConfirmed(false)
    }
  }, [
    action,
    data?.attempts,
    lifecycleAction.isPending,
    lifecycleAction.isError,
  ])

  useEffect(() => {
    if (data?.attempts.some(
      row => row.mode === 'successor' && row.state === 'failed',
    )) {
      onSuccessorSubmitted('')
    }
  }, [data?.attempts, onSuccessorSubmitted])

  const metricKeys = [
    ['DQ score', 'dq_score_pct'],
    ['Total findings', 'total_issues'],
    ['Issue groups', 'issue_groups'],
    ['Total records', 'total_records'],
    ['Affected patients', 'affected_people'],
    ['Clean patients', 'clean_people'],
  ] as const

  function metricValue(
    value: number,
    field: string,
  ) {
    return field === 'dq_score_pct'
      ? `${formatNumber(value)}%`
      : formatNumber(value)
  }

  return (
    <section className="space-y-4 p-5">

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="font-semibold">{t('Execute correction')}</h2>
          <p className="mt-1 text-sm text-muted-foreground">
            {t('Apply the approved proposal to a new Silver revision.')}
          </p>
        </div>

        <button
          className={secondaryButton}
          disabled={lifecycle.isFetching}
          onClick={() => void lifecycle.refetch()}
        >
          <RefreshCw className="size-4"/>
          {t('Refresh')}
        </button>
      </div>

      {lifecycle.isPending && (
        <p className="text-sm">{t('Loading execution status')}</p>
      )}

      {(lifecycle.isError || (
        lifecycle.isSuccess && !identityMatches
      )) && (
        <p role="alert" className="text-sm text-red-600">
          {t('Execution status unavailable')}
        </p>
      )}

      {data && (
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <span className="text-muted-foreground">
            {t('Status')}:
          </span>
          <span className="font-medium">
            {t(execution?.status ?? latest?.state ?? data.correction_run.status)}
          </span>
        </div>
      )}

      {data && canStartExecution(data) && (
        <div className="space-y-3">
          {allowPartial === null && (
            <p className="text-sm text-amber-600">
              {t('Publication policy unavailable')}
            </p>
          )}

          <label className="flex items-start gap-2 text-sm">
            <input
              type="checkbox"
              checked={confirmed}
              disabled={!canStartExecution(data) || requested}
              onChange={event => setConfirmed(event.target.checked)}
            />
            {t('I confirm applying the approved correction.')}
          </label>

          <div className="flex justify-end">
            <button
              className={primaryButton}
              disabled={!canExecute}
              onClick={() => {
                if (!canExecute) return

                onLockChange(true)
                setRequested(true)
                mutation.mutate()
              }}
            >
              <Play className="size-4"/>
              {t(mutation.isPending
                ? 'Submitting'
                : 'Execute correction')}
            </button>
          </div>
        </div>
      )}

      {latest && (
        <div className="space-y-2 rounded-md border p-4 text-sm">
          <p className="font-medium">{t('Airflow execution')}</p>
          <p className="break-all font-mono text-xs">{latest.run_id}</p>
          <p>{t('Mode')}: {t(latest.mode)}</p>
          <p>{t('Status')}: {t(latest.state)}</p>
          <LiveTaskProgress
            dagId="medharmoniq_correction_lifecycle_pipeline"
            runId={latest.run_id}
            active={Boolean(active)}
          />
        </div>
      )}

      {(running || busyExecution) && (
        <div className="space-y-2">
          <p className="text-sm text-muted-foreground">
            {t('Correction execution in progress.')}
          </p>

        </div>
      )}

      {mutation.isError && (
        <p role="alert" className="text-sm text-red-600">
          {mutation.error.message}
          {' · '}
          {t('Refresh execution status before retrying.')}
        </p>
      )}

      {failed && !recovered && (
        <p role="alert" className="rounded-md border border-amber-500/30 p-3 text-sm text-amber-700">
          {t('Airflow failed. Check execution ledger before retrying.')}
        </p>
      )}

      {failed && recovered && (
        <p className="text-sm text-muted-foreground">
          {t('Historical Airflow failure')}
        </p>
      )}

      {execution && (
        <div className="space-y-2 rounded-md border p-4 text-sm">
          <p>
            {t('Execution ID')}:
            <code className="ml-2 break-all">{execution.execution_id}</code>
          </p>

          <p>
            Proposal ID:
            <code className="ml-2 break-all">
              {execution.proposal_id}
            </code>
          </p>

          <p>
            {t('Operations')}: {formatNumber(execution.operation_count)}
          </p>

          <p>
            {t('Execution status')}: {t(execution.status)}
          </p>

          {execution.status === 'APPLIED' && !recheck && (
            <p className="text-amber-600">
              {t('Revision applied. Verified DQ recheck is pending.')}
            </p>
          )}

          {recheck && (
            <p>
              {t('DQ recheck ID')}:
              <code className="ml-2 break-all">{recheck.dq_run_id}</code>
            </p>
          )}
        </div>
      )}

      {rollback && (
        <div className="space-y-2 rounded-md border p-4 text-sm">
          <h3 className="font-semibold">
            {t('Rollback result')}
          </h3>

          <p>
            {t('Rollback ID')}:
            <code className="ml-2 break-all">
              {rollback.rollback_id}
            </code>
          </p>

          <p>
            {t('Status')}: {t(rollback.status)}
          </p>

          {rollback.status === 'VERIFIED' && (
            <p className="rounded-md bg-emerald-500/10 p-3 text-emerald-600">
              {t('Rollback verified. Parent snapshot restored.')}
            </p>
          )}
        </div>
      )}

      {execution?.status === 'APPLIED' && recheck && comparison.isPending && (
        <p className="text-sm">{t('Verifying DQ comparison')}</p>
      )}

      {comparison.isError && (
        <div className="space-y-2">
          <p role="alert" className="text-sm text-red-600">
            {t('Unable to verify DQ comparison.')}
          </p>
          <button
            className={secondaryButton}
            onClick={() => void comparison.refetch()}
          >
            {t('Retry')}
          </button>
        </div>
      )}

      {verified && values && (
        <div className="space-y-4 border-t pt-5">
          <div className="flex items-center justify-between">
            <h3 className="font-semibold">
              {t('DQ comparison before and after')}
            </h3>
            <span className="rounded-md bg-emerald-500/10 px-3 py-1 text-xs text-emerald-600">
              {t('Verified')}
            </span>
          </div>

          <div className="overflow-x-auto rounded-md border">
            <table className="w-full text-left text-sm">
              <thead className="bg-muted/60 text-xs">
                <tr>
                  <th className="p-3">{t('Metric')}</th>
                  <th className="p-3 text-right">{t('Before')}</th>
                  <th className="p-3 text-right">{t('After')}</th>
                  <th className="p-3 text-right">{t('Change')}</th>
                </tr>
              </thead>
              <tbody>
                {metricKeys.map(([label, field]) => {
                  const before = values.before[field]
                  const after = values.after[field]
                  const change = after - before

                  return (
                    <tr key={field} className="border-t">
                      <td className="p-3 font-medium">{t(label)}</td>
                      <td className="p-3 text-right tabular-nums">
                        {metricValue(before, field)}
                      </td>
                      <td className="p-3 text-right tabular-nums">
                        {metricValue(after, field)}
                      </td>
                      <td className="p-3 text-right tabular-nums">
                        {change > 0 ? '+' : ''}
                        {formatNumber(Number(change.toFixed(2)))}
                        {field === 'dq_score_pct' ? ' pp' : ''}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>

          <div className="rounded-md border border-emerald-500/30 p-4 text-sm">
            <p className="font-medium">
              {t('Verified target rule')}: {values.target_rule}
            </p>
            <p>
              {t('Regressed rules')}: {values.regressed_rules}
            </p>
          </div>

          <div className="overflow-x-auto rounded-md border">
            <table className="w-full text-sm">
              <thead className="bg-muted/60 text-xs">
                <tr>
                  <th className="p-3 text-left">{t('Rule')}</th>
                  <th className="p-3 text-right">{t('Before')}</th>
                  <th className="p-3 text-right">{t('After')}</th>
                  <th className="p-3 text-right">{t('Resolved findings')}</th>
                </tr>
              </thead>
              <tbody>
                {values.rules.filter(
                  rule => rule.reduction > 0
                  || rule.rule_id === values.target_rule,
                ).map(rule => (
                  <tr key={rule.rule_id} className="border-t">
                    <td className="p-3">{rule.rule_id}</td>
                    <td className="p-3 text-right">{rule.before}</td>
                    <td className="p-3 text-right">{rule.after}</td>
                    <td className="p-3 text-right">{rule.reduction}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <p className="text-sm text-muted-foreground">
            {t('Correction and DQ recheck have been verified.')}
          </p>
        </div>
      )}
      {execution && (
        <div className="space-y-4 border-t pt-5">
          <h3 className="font-semibold">
            {t('Correction lifecycle')}
          </h3>

          {(canRollback || canSuccessor) && (
            <div className="flex flex-wrap items-center justify-end gap-3">
              {canRollback && (
                <button
                  type="button"
                  className={secondaryButton}
                  aria-expanded={rollbackOpen}
                  onClick={() => {
                    setRollbackOpen(value => !value)
                    setActionConfirmed(false)
                  }}
                >
                  {t('Rollback')}
                </button>
              )}

              {canSuccessor && (
                <button
                  type="button"
                  className={primaryButton}
                  onClick={() => {
                    setAction('successor')
                    lifecycleAction.mutate('successor')
                  }}
                >
                  {t('Continue Review')}
                </button>
              )}
            </div>
          )}

          {canRollback && rollbackOpen && (
            <div className="space-y-3 rounded-md border p-4">
              <p className="font-medium">{t('Rollback')}</p>
              <p className="text-sm text-muted-foreground">
                {t('Restore the verified parent snapshot.')}
              </p>

              <input
                className="w-full rounded-md border bg-background p-2 text-sm"
                placeholder={t('Reviewer')}
                value={reviewer}
                maxLength={128}
                onChange={e => setReviewer(e.target.value)}
              />

              <textarea
                className="w-full rounded-md border bg-background p-2 text-sm"
                placeholder={t('Rollback reason')}
                value={reason}
                maxLength={2000}
                onChange={e => setReason(e.target.value)}
              />

              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={actionConfirmed}
                  onChange={e => setActionConfirmed(e.target.checked)}
                />
                {t('I confirm restoring the parent snapshot.')}
              </label>

              <button
                className={secondaryButton}
                disabled={
                  !reviewer.trim()
                  || reason.trim().length < 8
                  || !actionConfirmed
                }
                onClick={() => {
                  setAction('rollback')
                  lifecycleAction.mutate('rollback')
                }}
              >
                {t('Rollback')}
              </button>
            </div>
          )}

          {(action || active) && (
            <p className="text-sm text-muted-foreground">
              {t('Lifecycle operation in progress.')}
            </p>
          )}

          {lifecycleAction.isError && (
            <p role="alert" className="text-sm text-red-600">
              {lifecycleAction.error.message}
              {' · '}
              {t('Refresh execution status before retrying.')}
            </p>
          )}
        </div>
      )}
    </section>
  )
}
