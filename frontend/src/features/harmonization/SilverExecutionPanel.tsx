import { useRef, useState } from 'react'
import { Database, Play, CheckCircle2 } from 'lucide-react'
import { Link } from 'react-router-dom'
import { z } from 'zod'
import {
  useSubmitHarmonization,
  useHarmonizationStatus,
  useHarmonizationResult,
  usePublishedSilver,
} from '../../api/hooks/use-harmonization'
import { useQueryClient } from '@tanstack/react-query'
import { useExecutionHistory } from '../../api/hooks/use-harmonization-history'
import { ApiError } from '../../api/errors'
import type { HarmonizationRun } from '../../api/services/harmonization'
import type { ApprovalReceipt } from './review'
import { formatNumber } from '../../shared/utils/format'

const manifestSchema = z.object({
  status: z.literal('PUBLISHED'),
  source: z.string(),
  batch_id: z.string(),
  approval_id: z.string(),
  attempt_id: z.string(),
  partial: z.boolean(),
  staging_status: z.string(),
  snapshot_version: z.number().int().nonnegative(),
  record_quarantine_count: z.number().int().nonnegative(),
  tables: z.unknown(),
  artifacts: z.record(z.string(), z.unknown()),
})

interface Props {
  approval: ApprovalReceipt
}

export function SilverExecutionPanel({ approval }: Props) {
  const queryClient = useQueryClient()

  const history = useExecutionHistory(
    approval.source,
    approval.batch_id,
    approval.approval_id,
  )

  const [submittedRun, setSubmittedRun] =
    useState<HarmonizationRun | null>(null)

  const recoveredRun =
    history.data?.active[0] ?? history.data?.latest ?? null

  const run = submittedRun ?? recoveredRun

  const recoveryBlocked =
    history.isPending || history.isError ||
    history.isFetching ||
    (history.data?.active_count ?? 0) > 1

  const [error, setError] = useState('')
  const [allowPartial, setAllowPartial] = useState(false)
  const [confirmed, setConfirmed] = useState(false)
  const [submissionUncertain, setSubmissionUncertain] = useState(false)

  const lock = useRef(false)
  const submission = useRef<{
    key: string
    allowPartial: boolean
    retryRunId?: string
  } | null>(null)

  const submit = useSubmitHarmonization()
  const status = useHarmonizationStatus(run?.run_id ?? '')

  const state = status.data?.state ?? run?.state
  const terminal = state === 'success' || state === 'failed'
  const running = Boolean(run && !terminal)
  const executedPartialPolicy =
    status.data?.conf?.allow_partial === true
  const policyLocked =
    recoveryBlocked || running || submit.isPending ||
    state === 'success' || submissionUncertain

  const showExecutedPolicy = running || state === 'success'

  const knownExecutedPolicy =
    typeof status.data?.conf?.allow_partial === 'boolean'
      ? status.data.conf.allow_partial
      : recoveredRun?.run_id === run?.run_id
        ? recoveredRun?.allow_partial
        : undefined

  const displayedPolicy = showExecutedPolicy
    ? knownExecutedPolicy
    : allowPartial

  const result = useHarmonizationResult(
    status.data?.state === 'success'
      ? run?.run_id ?? '' : '',
  )

  const verifiedResult = result.data &&
    result.data.run_id === run?.run_id &&
    result.data.source === approval.source &&
    result.data.batch_id === approval.batch_id &&
    result.data.approval_id === approval.approval_id &&
    (!result.data.partial || executedPartialPolicy)
      ? result.data : null

  const attemptId = verifiedResult?.attempt_id ?? ''

  const publication = usePublishedSilver(
    approval.source,
    approval.batch_id,
    approval.approval_id,
    status.data?.state === 'success' ? attemptId : '',
    executedPartialPolicy,
  )

  const parsed = manifestSchema.safeParse(publication.data)

  const manifest = parsed.success &&
    parsed.data.source === approval.source &&
    parsed.data.batch_id === approval.batch_id &&
    parsed.data.approval_id === approval.approval_id &&
    parsed.data.attempt_id === attemptId &&
    parsed.data.partial === verifiedResult?.partial &&
    (!parsed.data.partial || executedPartialPolicy)
      ? parsed.data : null

  async function execute() {
    if (
      recoveryBlocked || lock.current || running ||
      status.isError || state === 'success' ||
      (allowPartial && !confirmed)
    ) return

    lock.current = true
    setError('')

    try {
      if (!submission.current) {
        submission.current = {
          key: crypto.randomUUID(),
          allowPartial,
          retryRunId: state === 'failed' ? run?.run_id : undefined,
        }
      }

      const current = submission.current

      const result = await submit.mutateAsync({
        body: {
          source: approval.source,
          batch_id: approval.batch_id,
          approval_id: approval.approval_id,
          allow_partial: current.allowPartial,
          ...(current.retryRunId
            ? { retry_run_id: current.retryRunId }
            : {}),
        },
        idempotencyKey: current.key,
      })

      setSubmittedRun(result)

      void queryClient.invalidateQueries({
        queryKey: [
          'execution-history',
          approval.source,
          approval.batch_id,
          approval.approval_id,
        ],
      })
      submission.current = null
      setSubmissionUncertain(false)
    } catch (err) {
      const definitive =
        err instanceof ApiError &&
        [400, 401, 403, 404, 409, 422].includes(err.status)

      setSubmissionUncertain(!definitive)

      if (definitive) {
        submission.current = null
      }

      const details = err instanceof ApiError
        ? err.details as { detail?: unknown } | null
        : null

      setError(
        typeof details?.detail === 'string'
          ? details.detail
          : err instanceof Error
            ? err.message : 'Submission failed.',
      )
    } finally {
      lock.current = false
    }
  }

  const qualityPath = `/quality?${new URLSearchParams({
    source: approval.source,
    batch: approval.batch_id,
    approval: approval.approval_id,
    attempt: attemptId,
    partial: String(manifest?.partial ?? false),
  })}`

  return (
    <section className="space-y-5 rounded-lg border bg-card p-5">
      <div className="flex items-center gap-3">
        <Database className="text-primary" size={22} />

        <div>
          <h2 className="text-lg font-semibold">
            Silver harmonization
          </h2>
          <p className="text-sm text-muted-foreground">
            Transform approved mappings into validated OMOP snapshots.
          </p>
        </div>
      </div>

      <div className="rounded-md border bg-muted/30 p-4">
        <p className="text-xs text-muted-foreground">
          Approved mapping version
        </p>
        <p className="mt-1 break-all font-mono text-sm">
          {approval.approval_id}
        </p>
        <fieldset disabled={policyLocked} className="mt-4 space-y-3">
          <legend className="mb-2 text-sm font-medium">
            Publication policy
          </legend>

          <label className="flex items-center gap-2 text-sm">
            <input
              type="radio"
              name="silver-policy"
              checked={displayedPolicy === false}
              onChange={() => {
                setAllowPartial(false)
                setConfirmed(false)
              }}
              className="accent-primary"
            />
            Strict — complete snapshots only
          </label>

          <label className="flex items-center gap-2 text-sm">
            <input
              type="radio"
              name="silver-policy"
              checked={displayedPolicy === true}
              onChange={() => {
                setAllowPartial(true)
                setConfirmed(false)
              }}
              className="accent-primary"
            />
            Allow partial — validated partial snapshots
          </label>

          {showExecutedPolicy && displayedPolicy === undefined && (
            <p className="text-sm text-muted-foreground">
              Recovering executed publication policy...
            </p>
          )}

          {displayedPolicy === true && (
            <div className="space-y-3 rounded-md border border-warning/30 bg-warning/5 p-3">
              <p className="text-sm text-warning">
                Some records or mappings may be excluded.
                Validation remains mandatory. Gold eligibility
                is assessed separately.
              </p>

              {showExecutedPolicy ? (
                <p className="text-sm text-muted-foreground">
                  Allow partial policy recorded by the backend.
                </p>
              ) : (
              <label className="flex items-start gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={confirmed}
                  onChange={e => setConfirmed(e.target.checked)}
                  className="mt-1 accent-primary"
                />
                I authorize publication of a validated partial snapshot.
              </label>
              )}
            </div>
          )}
        </fieldset>

        {submissionUncertain && (
          <p className="mt-3 text-sm text-warning">
            Submission outcome is uncertain. Retry using the same
            request and idempotency key.
          </p>
        )}
      </div>

      {history.isPending && (
        <p className="text-sm text-muted-foreground">
          Recovering execution history...
        </p>
      )}

      {history.isError && (
        <div role="alert" className="space-y-2 rounded-md border p-3">
          <p className="text-sm text-error">
            Execution history unavailable. Execution is blocked.
          </p>
          <button
            className="text-sm text-primary underline"
            onClick={() => void history.refetch()}
          >
            Retry recovery
          </button>
        </div>
      )}

      {(history.data?.active_count ?? 0) > 1 && (
        <p role="alert" className="text-sm text-warning">
          Multiple active executions detected.
          New submissions are blocked.
        </p>
      )}

      {recoveredRun && !submittedRun && (
        <p className="text-sm text-muted-foreground">
          Execution recovered from Airflow.{' '}
          {history.data?.total} historical execution(s).
        </p>
      )}

      <button
        disabled={
          recoveryBlocked || status.isError ||
          running || submit.isPending || state === 'success' ||
          (allowPartial && !confirmed)
        }
        onClick={() => void execute()}
        className="flex items-center gap-2 rounded-md bg-primary px-4 py-2.5 text-sm font-medium text-primary-foreground disabled:opacity-50"
      >
        <Play size={16} />
        {submit.isPending ? 'Submitting...'
          : running ? 'Harmonization in progress'
            : state === 'failed' ? 'Retry'
              : state === 'success' ? 'Execution completed'
                : 'Run Silver harmonization'}
      </button>

      {error && (
        <p role="alert" className="text-sm text-error">{error}</p>
      )}

      {run && (
        <div className="space-y-3 rounded-md border p-4">
          <p className="text-sm font-medium">
            Airflow execution
          </p>

          <p className="break-all font-mono text-xs">
            {run.run_id}
          </p>

          <p className="text-sm">
            State: <strong>{state ?? 'Unknown'}</strong>
          </p>

          {run.execution_mode && (
            <p className="text-sm">
              Execution mode: <strong>{
                run.execution_mode === 'RESUME_PUBLICATION'
                  ? 'Resume publication'
                  : run.execution_mode === 'VALIDATE_EXISTING'
                    ? 'Validate existing snapshot'
                    : 'New attempt'
              }</strong>
            </p>
          )}

          <p className="text-sm">
            Executed policy: {
              !status.data?.conf ? 'Unknown'
                : executedPartialPolicy ? 'Allow partial' : 'Strict'
            }
          </p>

          <p className="break-all text-xs text-muted-foreground">
            Attempt: {attemptId || 'Assigned by backend'}
          </p>

          {running && (
            <p className="text-xs text-muted-foreground">
              Waiting for transformation, validation and publication.
              Detailed progress is not provided by this API.
            </p>
          )}

          {status.isError && (
            <button
              className="text-sm text-warning underline"
              onClick={() => void status.refetch()}
            >
              Status unavailable — retry
            </button>
          )}

          {state === 'failed' && (
            <p className="text-sm text-error">
              Harmonization failed. Silver is not verified.
            </p>
          )}
        </div>
      )}

      {status.data?.state === 'success' && (
        <div className="space-y-3 rounded-md border p-4">
          <h3 className="font-medium">Publication verification</h3>

          {result.isPending && (
            <p className="text-sm text-muted-foreground">
              Retrieving execution result...
            </p>
          )}

          {result.isError && (
            <button
              className="text-sm text-warning underline"
              onClick={() => void result.refetch()}
            >
              Execution result unavailable — retry
            </button>
          )}

          {result.isSuccess && !verifiedResult && (
            <p role="alert" className="text-sm text-error">
              Execution result does not match the approved snapshot policy.
            </p>
          )}


          {verifiedResult && publication.isPending && (
            <p className="text-sm text-muted-foreground">
              Verifying published snapshot...
            </p>
          )}

          {publication.isError && (
            <div className="space-y-2">
              <p className="text-sm text-error">
                Unable to verify Silver publication.
              </p>
              <button
                className="text-sm text-primary underline"
                onClick={() => void publication.refetch()}
              >
                Retry verification
              </button>
            </div>
          )}

          {publication.isSuccess && !manifest && (
            <p role="alert" className="text-sm text-error">
              Invalid or mismatched publication metadata.
            </p>
          )}

          {manifest && (
            <>
              <div className="flex items-center gap-2 text-success">
                <CheckCircle2 size={18} />
                <strong>Silver snapshot published and verified</strong>
              </div>

              {manifest.partial && (
                <div role="status" className="rounded-md border border-warning/30 bg-warning/5 p-3 text-sm text-warning">
                  Partial Silver snapshot published.
                  Review excluded records during Data Quality assessment.
                </div>
              )}

              <div className="grid gap-3 sm:grid-cols-3">
                <div className="rounded-md bg-muted/40 p-3">
                  <p className="text-xs text-muted-foreground">
                    Published artifacts
                  </p>
                  <p className="mt-1 text-xl font-semibold">
                    {Object.keys(manifest.artifacts).length}
                  </p>
                </div>

                <div className="rounded-md bg-muted/40 p-3">
                  <p className="text-xs text-muted-foreground">
                    Quarantined records
                  </p>
                  <p className="mt-1 text-xl font-semibold">
                    {formatNumber(manifest.record_quarantine_count)}
                  </p>
                </div>

                <div className="rounded-md bg-muted/40 p-3">
                  <p className="text-xs text-muted-foreground">
                    Snapshot version
                  </p>
                  <p className="mt-1 text-xl font-semibold">
                    {manifest.snapshot_version}
                  </p>
                </div>
              </div>

              <Link
                to={qualityPath}
                className="inline-flex rounded-md bg-primary px-4 py-2.5 text-sm font-medium text-primary-foreground"
              >
                Continue to Data Quality
              </Link>
            </>
          )}
        </div>
      )}
    </section>
  )
}
