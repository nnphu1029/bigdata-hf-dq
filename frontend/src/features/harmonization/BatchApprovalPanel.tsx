import { useTranslation } from 'react-i18next'
import { useRef, useState } from 'react'
import { ShieldCheck } from 'lucide-react'
import {
  useMappingReview,
  useApproveMapping,
} from '../../api/hooks/use-harmonization'
import type { ProposalDetail } from '../../api/services/harmonization'
import { QueryState } from '../../shared/components/QueryState'
import { MappingReviewEditor } from './MappingReviewEditor'
import {
  reviewSnapshotSchema,
  approvalReceiptSchema,
  createDraft,
  validateReview,
  buildApprovalRequest,
  type ReviewSnapshot,
  type ReviewColumn,
  type ApprovalReceipt,
} from './review'

interface Draft {
  snapshot: ReviewSnapshot
  columns: ReviewColumn[]
}

interface Props {
  proposal: ProposalDetail
  onApproved: (receipt: ApprovalReceipt) => void
}

const fieldClass =
  'h-10 rounded-md border bg-background px-3 text-sm'

export function BatchApprovalPanel({
  proposal,
  onApproved,
}: Props) {
  const { t } = useTranslation()
  const [datasetId, setDatasetId] = useState(
    proposal.datasets[0]?.dataset_id ?? '',
  )
  const [drafts, setDrafts] = useState<Record<string, Draft>>({})
  const [reviewer, setReviewer] = useState('')
  const [reason, setReason] = useState('REVIEW_RESOLVED')
  const [confirmed, setConfirmed] = useState(false)
  const [error, setError] = useState('')
  const [receipt, setReceipt] = useState<ApprovalReceipt | null>(null)

  const lock = useRef(false)
  const submission = useRef<{
    payload: string
    key: string
  } | null>(null)

  const approval = useApproveMapping()

  const review = useMappingReview(
    proposal.source,
    proposal.batch_id,
    proposal.proposal_id,
    datasetId,
  )

  const parsed = reviewSnapshotSchema.safeParse(review.data)

  const snapshot = parsed.success &&
    parsed.data.source === proposal.source &&
    parsed.data.batch_id === proposal.batch_id &&
    parsed.data.batch_proposal_id === proposal.proposal_id &&
    parsed.data.dataset_id === datasetId
      ? parsed.data : null

  const saved = drafts[datasetId]

  const stale = Boolean(
    saved && snapshot && (
      saved.snapshot.proposal_mapping_sha256 !==
        snapshot.proposal_mapping_sha256 ||
      saved.snapshot.manifest_sha256 !== snapshot.manifest_sha256 ||
      saved.snapshot.proposal_run_id !== snapshot.proposal_run_id
    ),
  )

  const columns = saved?.columns ??
    (snapshot ? createDraft(snapshot) : [])

  const completed = proposal.datasets.filter(item => {
    const draft = drafts[item.dataset_id]

    return draft &&
      validateReview(draft.snapshot, draft.columns).length === 0
  }).length

  const allReady = completed === proposal.datasets.length

  const disabled = approval.isPending || Boolean(receipt)

  function saveDraft(next: ReviewColumn[]) {
    if (!snapshot || stale || disabled) return

    setDrafts(previous => ({
      ...previous,
      [datasetId]: {
        snapshot,
        columns: next,
      },
    }))

    setConfirmed(false)
    setError('')
  }

  async function approve() {
    if (
      lock.current || disabled ||
      !allReady || !confirmed || stale
    ) return

    lock.current = true
    setError('')

    try {
      const body = buildApprovalRequest(
        Object.values(drafts),
        proposal.datasets.map(item => item.dataset_id),
        reviewer,
        reason,
      )

      const payload = JSON.stringify(body)

      if (submission.current?.payload !== payload) {
        submission.current = {
          payload,
          key: crypto.randomUUID(),
        }
      }

      const result = await approval.mutateAsync({
        body,
        idempotencyKey: submission.current.key,
      })

      const approved = approvalReceiptSchema.parse(result)

      if (
        approved.source !== proposal.source ||
        approved.batch_id !== proposal.batch_id ||
        approved.dataset_count !== proposal.datasets.length
      ) {
        throw new Error('Approval receipt identity mismatch.')
      }

      setReceipt(approved)
      onApproved(approved)
      submission.current = null
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : t("Approval failed."),
      )
    } finally {
      lock.current = false
    }
  }

  return (
    <section className="space-y-5 rounded-lg border bg-card p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold">
            {t("Human review & approval")}
          </h2>

          <p className="mt-1 text-sm text-muted-foreground">
            {t("Review every dataset before publishing an approval.")}
          </p>
        </div>

        <span className="text-sm font-medium text-primary">
          {t('{{done}}/{{total}} datasets ready', { done: completed, total: proposal.datasets.length })}
        </span>
      </div>

      <progress
        aria-label={t("Dataset review progress")}
        className="h-2 w-full accent-primary"
        max={proposal.datasets.length}
        value={completed}
      />

      <div className="flex flex-wrap gap-2">
        {proposal.datasets.map(item => {
          const draft = drafts[item.dataset_id]

          const ready = draft &&
            validateReview(draft.snapshot, draft.columns).length === 0

          return (
            <button
              key={item.dataset_id}
              disabled={approval.isPending}
              onClick={() => setDatasetId(item.dataset_id)}
              className={`rounded-md border px-3 py-2 text-sm ${
                datasetId === item.dataset_id
                  ? 'border-primary bg-primary/10'
                  : 'bg-background'
              }`}
            >
              {item.dataset_id}
              {ready && (
                <span className="ml-2 text-success">{t("Ready")}</span>
              )}
            </button>
          )
        })}
      </div>

      {review.isPending && <QueryState state="loading" />}

      {review.isError && (
        <QueryState
          state="error"
          message={t("Unable to load review snapshot.")}
          onRetry={() => void review.refetch()}
        />
      )}

      {review.isSuccess && !snapshot && (
        <p role="alert" className="text-sm text-error">
          {t("Invalid review snapshot. Approval is unavailable.")}
        </p>
      )}

      {stale && (
        <div className="rounded-md border p-4 text-sm text-warning">
          {t("Review snapshot has changed.")}

          <button
            disabled={disabled}
            className="ml-3 underline"
            onClick={() => {
              setDrafts(previous => {
                const next = { ...previous }
                delete next[datasetId]
                return next
              })
              setConfirmed(false)
            }}
          >
            {t("Discard stale draft")}
          </button>
        </div>
      )}

      {snapshot && !stale && (
        <>
          <MappingReviewEditor
            key={datasetId}
            snapshot={snapshot}
            columns={columns}
            onChange={saveDraft}
            disabled={disabled}
          />

          <button
            disabled={
              disabled ||
              validateReview(snapshot, columns).length > 0
            }
            onClick={() => saveDraft(columns)}
            className="rounded-md border px-4 py-2 text-sm disabled:opacity-50"
          >
            {t("Save dataset review")}
          </button>
        </>
      )}

      <div className="space-y-4 border-t pt-5">
        <h3 className="font-semibold">{t("Batch approval")}</h3>

        <fieldset
          disabled={disabled}
          className="grid gap-4 sm:grid-cols-2"
        >
          <label className="grid gap-2 text-sm">
            {t("Reviewer")}
            <input
              className={fieldClass}
              value={reviewer}
              maxLength={128}
              placeholder={t("Reviewer name")}
              onChange={e => {
                setReviewer(e.target.value)
                setConfirmed(false)
              }}
            />
          </label>

          <label className="grid gap-2 text-sm">
            {t("Reason code")}
            <select
              className={fieldClass}
              value={reason}
              onChange={e => {
                setReason(e.target.value)
                setConfirmed(false)
              }}
            >
              <option value="MAPPING_CONFIRMED">
                {t("Mapping confirmed")}
              </option>
              <option value="MAPPING_CORRECTED">
                {t("Mapping corrected")}
              </option>
              <option value="REVIEW_RESOLVED">
                {t("Review resolved")}
              </option>
            </select>
          </label>

          <label className="flex items-start gap-2 text-sm sm:col-span-2">
            <input
              type="checkbox"
              checked={confirmed}
              onChange={e => setConfirmed(e.target.checked)}
              className="mt-1 accent-primary"
            />
            {t("I have reviewed the dataset mappings and authorize publication of this approval.")}
          </label>
        </fieldset>

        <button
          disabled={
            disabled || !allReady || !confirmed || stale ||
            !reviewer.trim() || !reason.trim()
          }
          onClick={() => void approve()}
          className="flex items-center gap-2 rounded-md bg-primary px-4 py-2.5 text-sm font-medium text-primary-foreground disabled:opacity-50"
        >
          <ShieldCheck size={16} />
          {approval.isPending
            ? t("Publishing approval...")
            : receipt
              ? t("Batch approved")
              : t("Approve batch mapping")}
        </button>

        {error && (
          <div role="alert" className="whitespace-pre-wrap text-sm text-error">
            {t(error)}
          </div>
        )}

        {receipt && (
          <div className="rounded-md border bg-success/5 p-4">
            <p className="font-medium text-success">
              {t("Mapping approval published")}
            </p>
            <p className="mt-2 break-all font-mono text-xs">
              {receipt.approval_id}
            </p>
            <p className="mt-2 text-sm text-muted-foreground">
              {t('{{count}} approved datasets', { count: receipt.dataset_count })}
            </p>
          </div>
        )}
      </div>
    </section>
  )
}
