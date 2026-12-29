import { ManualCorrectionWorkspace } from './ManualCorrectionWorkspace'
import { Fragment, useEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { createPortal } from 'react-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { RefreshCw, ChevronDown } from 'lucide-react'

import type { CorrectionPublication } from '@/api/services/correction'

import {
  allowedDecisions,
  getReviewBundle,
  getProposalDetail,
  recordDecision,
  type ReviewRow,
  type ReviewDecision,
} from '@/api/services/correction-review'

import { formatNumber } from '@/shared/utils/format'

import {
  getLifecycleState,
  canStartExecution,
  executeCorrection,
} from '@/api/services/correction-lifecycle'

const PAGE_SIZE = 25

const buttonClass =
  'rounded-md border px-3 py-2 text-sm ' +
  'hover:bg-muted disabled:opacity-40'

const primaryButton =
  'rounded-md bg-primary px-4 py-2 text-sm ' +
  'font-medium text-primary-foreground disabled:opacity-40'

function ProposalDetail({
  publication, row, enabled, approvedCount, onRefresh,
}: {
  publication: CorrectionPublication
  row: ReviewRow
  enabled: boolean
  approvedCount: number
  onRefresh: () => Promise<unknown>
}) {
  const { t } = useTranslation()

  const [reviewer, setReviewer] = useState('')
  const [reason, setReason] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const [approvalRecorded, setApprovalRecorded] = useState(false)
  const submitting = useRef(false)

  const detail = useQuery({
    queryKey: [
      'correction', 'proposal-detail',
      publication.correction_run_id,
      row.proposal_id,
      row.proposal_sha256,
    ],
    queryFn: ({ signal }) =>
      getProposalDetail(publication, row, signal),
    enabled: row.origin === 'agent',
    staleTime: 300000,
  })

  const mutation = useMutation({
    mutationFn: async (decision: ReviewDecision) => {
      if (
        !detail.data
        || !allowedDecisions(row, approvedCount).includes(decision)
      ) {
        throw new Error('Decision is not permitted')
      }

      const result = await recordDecision(
        publication.correction_run_id,
        row.proposal_id,
        {
          manifest_sha256: detail.data.manifest_sha256,
          proposal_sha256: detail.data.proposal_sha256,
          reviewer: reviewer.trim(),
          reason: reason.trim(),
          decision,
        },
      )

      if (decision === 'approved_pending_apply') {
        setApprovalRecorded(true)

        const lifecycle = await getLifecycleState(
          publication.correction_run_id,
        )

        const identity = lifecycle.correction_run

        if (
          identity.source !== publication.source
          || identity.batch_id !== publication.batch_id
          || identity.dq_run_id !== publication.dq_run_id
          || !canStartExecution(lifecycle)
        ) {
          throw new Error(
            'Approval recorded. Verify execution status before continuing.',
          )
        }

        await executeCorrection(
          publication.correction_run_id,
          publication.allow_partial,
        )
      }

      return result
    },
    retry: false,
    onSettled: async () => {
      try {
        await onRefresh()
      } finally {
        submitting.current = false
      }
    },
  })

  const decisions = allowedDecisions(row, approvedCount)
  const proposal = detail.data?.proposal

  const canSubmit = Boolean(
    enabled
    && detail.isSuccess
    && !detail.isError
    && reviewer.trim().length >= 1
    && reviewer.trim().length <= 128
    && reason.trim().length >= 8
    && reason.trim().length <= 2000
    && confirmed
    && !mutation.isPending
    && !mutation.isSuccess
    && !approvalRecorded,
  )

  if (row.origin !== 'agent') {
    return (
      <p className="p-4 text-sm text-muted-foreground">
        {t('Manual proposals require a separate review workflow.')}
      </p>
    )
  }

  if (detail.isPending) {
    return (
      <p className="p-4 text-sm">
        {t('Loading proposal evidence')}
      </p>
    )
  }

  if (detail.isError || !proposal) {
    return (
      <div className="space-y-3 p-4">
        <p role="alert" className="text-sm text-red-600">
          {t('Unable to verify proposal evidence.')}
        </p>
        <button
          className={buttonClass}
          onClick={() => void detail.refetch()}
        >
          {t('Retry')}
        </button>
      </div>
    )
  }

  return (
    <div className="min-w-0 space-y-3 rounded-lg border bg-background p-3">
      <div className="grid gap-3 sm:grid-cols-3">
        <div>
          <p className="text-xs text-muted-foreground">
            {t('OMOP table')}
          </p>
          <p className="font-medium">{proposal.table || '—'}</p>
        </div>

        <div>
          <p className="text-xs text-muted-foreground">
            {t('Fix type')}
          </p>
          <p className="font-medium">{proposal.fix_type}</p>
        </div>

        <div>
          <p className="text-xs text-muted-foreground">
            {t('Confidence')}
          </p>
          <p className="font-medium">
            {formatNumber(proposal.confidence * 100)}%
          </p>
        </div>
      </div>

      <div className="rounded-md bg-muted/40 p-4">
        <p className="mb-1 font-medium">
          {t('Recommendation')}
        </p>
        <p className="whitespace-pre-wrap text-sm">
          {proposal.recommendation || '—'}
        </p>

        <p className="mb-1 mt-3 font-medium">
          {t('Explanation')}
        </p>
        <p className="whitespace-pre-wrap text-sm">
          {proposal.explanation || '—'}
        </p>
      </div>

      {!proposal.ops.length && (
        <p className="rounded-md border border-amber-500/30 bg-amber-500/5 p-3 text-sm">
          {t('No executable operations. Manual assessment is required.')}
        </p>
      )}

      <div className="max-h-[36rem] space-y-3 overflow-auto">
        {proposal.ops.map((op, index) => (
          <div
            key={`${op.table}:${op.record_id}:${op.column}:${index}`}
            className="rounded-md border p-4"
          >
            <p className="mb-3 text-sm font-medium">
              {op.kind.toUpperCase()} · {op.table}
              {' #'}{op.record_id}
              {op.column && ` · ${op.column}`}
            </p>

            {op.kind === 'update' ? (
              <div className="grid gap-3 sm:grid-cols-2">
                <div className="rounded-md border p-3">
                  <p className="text-xs text-muted-foreground">
                    {t('Original value')}
                  </p>
                  <p className="mt-2 break-all font-mono text-sm">
                    {op.old === null ? 'NULL' : op.old}
                  </p>
                </div>
                <div className="rounded-md border border-emerald-500/40 bg-emerald-500/5 p-3">
                  <p className="text-xs text-muted-foreground">
                    {t('Proposed value')}
                  </p>
                  <p className="mt-2 break-all font-mono text-sm">
                    {op.new === null ? 'NULL' : op.new}
                  </p>
                </div>
              </div>
            ) : (
              <div className="grid gap-3 sm:grid-cols-2">
                <div className="rounded-md border border-red-500/30 p-3">
                  <p className="text-sm font-medium">
                    {t('Record proposed for deletion')}
                    {' #'}{op.record_id}
                  </p>
                  <pre className="mt-2 max-h-60 overflow-auto text-xs">
                    {JSON.stringify(op.expected_row, null, 2)}
                  </pre>
                </div>
                <div className="rounded-md border border-emerald-500/30 p-3">
                  <p className="text-sm font-medium">
                    {t('Record to retain')} #{op.new}
                  </p>
                  <pre className="mt-2 max-h-60 overflow-auto text-xs">
                    {JSON.stringify(op.keeper_row, null, 2)}
                  </pre>
                </div>
              </div>
            )}
          </div>
        ))}
      </div>

      {row.review_status !== 'pending' && (
        <div className="rounded-md border p-4 text-sm">
          <p>
            {t('Review status')}: {t(row.review_status)}
          </p>
          <p>{t('Reviewer')}: {row.reviewer ?? '—'}</p>
          <p>{t('Reviewed at')}: {row.reviewed_at ?? '—'}</p>
        </div>
      )}

      {enabled && row.review_status === 'pending' && (
        <div className="space-y-3 border-t pt-4">
          <h3 className="font-semibold">{t('Human review')}</h3>

          {approvedCount > 0 && row.ops_count > 0 && (
            <p className="text-sm text-amber-600">
              {t('Apply the approved proposal and recheck DQ first.')}
            </p>
          )}

          <label className="block space-y-1 text-sm">
            <span>{t('Reviewer')}</span>
            <input
              className="w-full rounded-md border bg-background p-2"
              value={reviewer}
              maxLength={128}
              onChange={event => setReviewer(event.target.value)}
            />
          </label>

          <label className="block space-y-1 text-sm">
            <span>{t('Review reason')}</span>
            <textarea
              className="w-full rounded-md border bg-background p-2"
              rows={3}
              value={reason}
              maxLength={2000}
              onChange={event => setReason(event.target.value)}
            />
            <span className="text-xs text-muted-foreground">
              {t('At least 8 characters required.')}
            </span>
          </label>

          <label className="flex items-start gap-2 text-sm">
            <input
              type="checkbox"
              checked={confirmed}
              onChange={event => setConfirmed(event.target.checked)}
            />
            {t('I have reviewed the evidence and confirm this decision.')}
          </label>

          <div className="flex flex-wrap justify-end gap-3">
            <button
              className="rounded-md border border-red-500/50 px-4 py-2 text-sm font-medium text-red-600 hover:bg-red-500/10 disabled:opacity-40"
              disabled={
                !canSubmit
                || !decisions.includes('rejected')
              }
              onClick={() => {
                if (canSubmit && decisions.includes('rejected')) {
                  mutation.mutate('rejected')
                }
              }}
            >
              {t('Reject proposal')}
            </button>

            {row.ops_count > 0 ? (
              <button
                className={primaryButton}
                disabled={
                  !canSubmit
                  || !decisions.includes('approved_pending_apply')
                }
                onClick={() => {
                  if (
                    canSubmit
                    && decisions.includes('approved_pending_apply')
                  ) {
                    if (submitting.current) return
                    submitting.current = true
                    mutation.mutate('approved_pending_apply')
                  }
                }}
              >
                {t(mutation.isPending
                  ? 'Submitting'
                  : 'Approve & Execute')}
              </button>
            ) : (
              <button
                className="rounded-md bg-amber-600 px-4 py-2 text-sm font-medium text-white hover:bg-amber-700 disabled:opacity-40"
                disabled={
                  !canSubmit
                  || !decisions.includes('accepted_risk')
                }
                onClick={() => {
                  if (
                    canSubmit
                    && decisions.includes('accepted_risk')
                  ) {
                    mutation.mutate('accepted_risk')
                  }
                }}
              >
                {t('Accept risk')}
              </button>
            )}
          </div>
        </div>
      )}

      {mutation.isError && (
        <p role="alert" className="text-sm text-red-600">
          {mutation.error.message}
        </p>
      )}

      {mutation.isSuccess && (
        <p className="text-sm font-medium text-emerald-600">
          {t(mutation.variables === 'approved_pending_apply'
            ? 'Correction execution submitted.'
            : 'Decision recorded. No execution has been triggered.')}
        </p>
      )}
    </div>
  )
}

export function CorrectionReviewWorkspace({
  publication,
  enabled,
  executionPanel,
}: {
  publication: CorrectionPublication
  enabled: boolean
  executionPanel?: ReactNode
}) {
  const { t } = useTranslation()

  const queryClient = useQueryClient()
  const [selected, setSelected] = useState('')
  const [filter, setFilter] = useState('all')
  const [fixable, setFixable] = useState('all')
  const [page, setPage] = useState(0)

  const review = useQuery({
    queryKey: [
      'correction', 'review',
      publication.correction_run_id,
      publication.manifest_sha256,
    ],
    queryFn: ({ signal }) =>
      getReviewBundle(publication, signal),
    staleTime: 5000,
  })

  const lifecycle = useQuery({
    queryKey: [
      'correction', 'lifecycle',
      publication.correction_run_id,
    ],
    queryFn: ({ signal }) =>
      getLifecycleState(publication.correction_run_id, signal),
    enabled: false,
  })

  const lifecycleMatches = Boolean(
    lifecycle.data
    && lifecycle.data.correction_run.source === publication.source
    && lifecycle.data.correction_run.batch_id === publication.batch_id
    && lifecycle.data.correction_run.dq_run_id === publication.dq_run_id,
  )

  const executedProposalId = lifecycleMatches
    ? lifecycle.data?.execution?.proposal_id
    : undefined

  const approvedRows = (review.data?.proposals ?? []).filter(
    row => row.review_status === 'approved_pending_apply'
      && row.ops_count > 0,
  )

  const executionProposalId = executedProposalId
    ?? (approvedRows.length === 1
      ? approvedRows[0].proposal_id
      : undefined)

  useEffect(() => {
    if (executionProposalId) {
      setSelected(executionProposalId)
    }
  }, [executionProposalId])

  const counts = review.data?.summary.counts

  const filtered = (review.data?.proposals ?? []).filter(row =>
    (filter === 'all' || row.review_status === filter)
    && (
      fixable === 'all'
      || (fixable === 'fixable' && row.ops_count > 0)
      || (fixable === 'manual' && row.ops_count === 0)
    )
  )

  const pages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE))
  const currentPage = Math.min(page, pages - 1)

  const rows = filtered.slice(
    currentPage * PAGE_SIZE,
    (currentPage + 1) * PAGE_SIZE,
  )

  return (
    <section className="overflow-hidden rounded-lg border bg-card">
      <div className="space-y-4 border-b p-5">
        <div className="flex items-center justify-between gap-3">
          <div>
            <h2 className="font-semibold">{t('Human review')}</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              {t('Inspect evidence before recording a decision.')}
            </p>
          </div>

          <button
            className={buttonClass}
            disabled={review.isFetching}
            onClick={() => void review.refetch()}
          >
            <RefreshCw className="size-4"/>
            <span className="sr-only">{t('Refresh')}</span>
          </button>
        </div>

        {review.isPending && <p>{t('Loading review status')}</p>}

        {review.isError && (
          <p role="alert" className="text-sm text-red-600">
            {t('Unable to load review status.')}
          </p>
        )}

        {counts && (
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {([
              'pending',
              'approved_pending_apply',
              'rejected',
              'accepted_risk',
            ] as const).map(key => (
              <div key={key} className="rounded-md border p-4">
                <p className="text-xs text-muted-foreground">
                  {t(key)}
                </p>
                <p className="mt-2 text-2xl font-semibold">
                  {formatNumber(counts[key])}
                </p>
              </div>
            ))}
          </div>
        )}

        <div className="flex flex-wrap gap-3">
          <select
            aria-label={t('Review status')}
            className="rounded-md border bg-background p-2 text-sm"
            value={filter}
            onChange={event => {
              setFilter(event.target.value)
              setPage(0)
              setSelected('')
            }}
          >
            <option value="all">{t('All review statuses')}</option>
            {[
              'pending',
              'approved_pending_apply',
              'rejected',
              'accepted_risk',
            ].map(key => (
              <option key={key} value={key}>{t(key)}</option>
            ))}
          </select>

          <select
            aria-label={t('Operations')}
            className="rounded-md border bg-background p-2 text-sm"
            value={fixable}
            onChange={event => {
              setFixable(event.target.value)
              setPage(0)
              setSelected('')
            }}
          >
            <option value="all">{t('All proposals')}</option>
            <option value="fixable">{t('Executable proposals')}</option>
            <option value="manual">{t('Operation-free proposals')}</option>
          </select>
        </div>
      </div>

      {review.isSuccess && (
        <>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="bg-muted/60 text-xs">
                <tr>
                  {['Rule', 'Origin', 'Risk', 'Operations',
                    'Review status', 'Details'].map(key => (
                    <th key={key} className="p-3">{t(key)}</th>
                  ))}
                </tr>
              </thead>

              <tbody>
                {rows.map(row => (
                  <Fragment key={row.proposal_id}>
                    <tr className="border-t hover:bg-muted/30">
                      <td className="p-3 font-mono text-xs">
                        {row.rule_id}
                      </td>
                      <td className="p-3">{t(row.origin)}</td>
                      <td className="p-3">{t(row.risk)}</td>
                      <td className="p-3">
                        {formatNumber(row.ops_count)}
                      </td>
                      <td className="p-3">{t(row.review_status)}</td>
                      <td className="p-3">
                        <button
                          className={buttonClass}
                          aria-expanded={selected === row.proposal_id}
                          onClick={() => setSelected(
                            selected === row.proposal_id
                              ? ''
                              : row.proposal_id,
                          )}
                        >
                          <ChevronDown className="size-4"/>
                          <span className="sr-only">{t('Details')}</span>
                        </button>
                      </td>
                    </tr>

                    {selected === row.proposal_id && (
                      <tr>
                        <td colSpan={6} className="bg-muted/30 p-3">
                          <div className={
                            row.proposal_id === executionProposalId
                              ? 'grid min-w-0 items-start gap-3 xl:grid-cols-[minmax(0,45fr)_minmax(0,55fr)]'
                              : 'min-w-0'
                          }>
                            <div className="min-w-0">
                              <ProposalDetail
                            key={row.proposal_id}
                            publication={publication}
                            row={row}
                            enabled={
                              enabled
                              && review.data.summary.review_enabled
                              && !review.isFetching
                            }
                            approvedCount={
                              review.data.summary.counts.approved_pending_apply
                            }
                            onRefresh={async () => {
                              await Promise.all([
                                review.refetch(),
                                queryClient.invalidateQueries({
                                  queryKey: [
                                    'correction',
                                    'lifecycle',
                                    publication.correction_run_id,
                                  ],
                                }),
                              ])
                            }}
                          />
                            </div>

                            {row.proposal_id === executionProposalId && (
                              <div
                                id="inline-correction-execution"
                                className="min-w-0 rounded-lg border bg-background"
                              />
                            )}
                          </div>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>

          {!rows.length && (
            <p className="p-6 text-center text-sm text-muted-foreground">
              {t('No correction proposals.')}
            </p>
          )}

          <div className="flex items-center justify-end gap-3 border-t p-4">
            <button
              className={buttonClass}
              disabled={currentPage === 0}
              onClick={() => {
                setPage(currentPage - 1)
                setSelected('')
              }}
            >
              {t('Previous page')}
            </button>

            <span className="text-sm">{currentPage + 1} / {pages}</span>

            <button
              className={buttonClass}
              disabled={currentPage + 1 >= pages}
              onClick={() => {
                setPage(currentPage + 1)
                setSelected('')
              }}
            >
              {t('Next page')}
            </button>
          </div>

          <details className="space-y-3 border-t p-5">
            <summary className="cursor-pointer font-semibold">
              {t('Review history')}
            </summary>

            {review.data.history.map(item => (
              <div
                key={item.proposal_id}
                className="rounded-md border p-3 text-sm"
              >
                <div className="flex flex-wrap justify-between gap-2">
                  <span className="font-medium">{t(item.decision)}</span>
                  <span>{item.reviewer}</span>
                </div>
                <p className="mt-1 whitespace-pre-wrap">{item.reason}</p>
                <p className="mt-2 text-xs text-muted-foreground">
                  {item.proposal_id} · {item.reviewed_at}
                </p>
              </div>
            ))}

            {!review.data.history.length && (
              <p className="text-sm text-muted-foreground">
                {t('No review decisions yet.')}
              </p>
            )}
          </details>
        </>
      )}

      <ManualCorrectionWorkspace
        key={publication.correction_run_id}
        publication={publication}
        enabled={
          enabled
          && review.data?.summary.review_enabled === true
          && !review.isFetching
          && review.data.summary.counts.approved_pending_apply === 0
        }
      />

      {executionPanel && (
        <InlineExecutionHost
          proposalId={executionProposalId}
          visible={
            selected === executionProposalId
            && rows.some(row => row.proposal_id === executionProposalId)
          }
        >
          {executionPanel}
        </InlineExecutionHost>
      )}
    </section>
  )
}


function InlineExecutionHost({
  proposalId,
  visible,
  children,
}: {
  proposalId?: string
  visible: boolean
  children: ReactNode
}) {
  const parking = useRef<HTMLDivElement>(null)
  const [host] = useState(() => document.createElement('div'))

  useEffect(() => {
    const target = proposalId && visible
      ? document.getElementById('inline-correction-execution')
      : null

    const destination = target ?? parking.current

    if (destination) {
      destination.appendChild(host)
    }

    return () => {
      host.remove()
    }
  })

  return (
    <>
      <div ref={parking} hidden/>
      {createPortal(children, host)}
    </>
  )
}
