import { z } from 'zod'
import { api } from '../client'
import type { CorrectionPublication } from './correction'

const prefix = '/correction-review'
const hex = z.string().regex(/^[a-f0-9]{32}$/)
const sha = z.string().regex(/^[a-f0-9]{64}$/)
const count = z.number().int().nonnegative()

const decisionSchema = z.enum([
  'approved_pending_apply',
  'rejected',
  'accepted_risk',
])

export type ReviewDecision = z.infer<typeof decisionSchema>

const reviewStatusSchema = z.enum([
  'pending',
  'approved_pending_apply',
  'rejected',
  'accepted_risk',
])

const summarySchema = z.object({
  correction_run_id: hex,
  source: z.string(),
  batch_id: hex,
  dq_run_id: hex,
  status: z.string(),
  manifest_sha256: sha,
  review_enabled: z.boolean(),
  counts: z.object({
    total: count,
    pending: count,
    approved_pending_apply: count,
    rejected: count,
    accepted_risk: count,
  }),
})

const rowSchema = z.object({
  proposal_id: z.string(),
  group_id: z.string(),
  rule_id: z.string(),
  origin: z.string(),
  risk: z.string(),
  ops_count: count,
  proposal_sha256: sha,
  operations_sha256: sha,
  review_status: reviewStatusSchema,
  reviewer: z.string().nullable(),
  reviewed_at: z.string().nullable(),
})

export type ReviewRow = z.infer<typeof rowSchema>

const proposalsSchema = z.object({
  correction_run_id: hex,
  total: count,
  proposals: z.array(rowSchema),
})

const recordedDecisionSchema = z.object({
  proposal_id: z.string(),
  decision: decisionSchema,
  reviewer: z.string(),
  reason: z.string(),
  reviewed_at: z.string(),
  proposal_sha256: sha,
  operations_sha256: sha,
})

const historySchema = z.object({
  correction_run_id: hex,
  total: count,
  decisions: z.array(recordedDecisionSchema),
})

const operationSchema = z.object({
  kind: z.enum(['update', 'delete']),
  table: z.string(),
  record_id: z.number().int().positive(),
  column: z.string().nullable(),
  old: z.string().nullable(),
  new: z.string().nullable(),
  expected_row: z.record(z.string(), z.unknown()).nullable(),
  keeper_row: z.record(z.string(), z.unknown()).nullable(),
})

const detailSchema = z.object({
  correction_run_id: hex,
  status: z.string(),
  manifest_sha256: sha,
  proposal_sha256: sha,
  proposal: z.object({
    correction_run_id: hex,
    source: z.string(),
    batch_id: hex,
    dq_run_id: hex,
    group_id: hex,
    rule_id: z.string(),
    table: z.string(),
    recommendation: z.string(),
    explanation: z.string(),
    fix_type: z.string(),
    confidence: z.number(),
    risk: z.string(),
    auto_fixable: z.boolean(),
    affected_rows: count,
    operation_count: count,
    ops: z.array(operationSchema),
  }),
})

const decisionRequestSchema = z.object({
  manifest_sha256: sha,
  proposal_sha256: sha,
  decision: decisionSchema,
  reviewer: z.string().trim().min(1).max(128),
  reason: z.string().trim().min(8).max(2000),
})

const decisionResultSchema = z.object({
  correction_run_id: hex,
  proposal_id: hex,
  decision: decisionSchema,
  status: z.literal('RECORDED'),
  execution_triggered: z.literal(false),
})

export function allowedDecisions(
  row: ReviewRow,
  approvedCount: number,
): ReviewDecision[] {
  if (
    row.review_status !== 'pending'
    || row.origin !== 'agent'
  ) return []

  if (row.ops_count === 0) {
    return ['rejected', 'accepted_risk']
  }

  return approvedCount === 0
    ? ['approved_pending_apply', 'rejected']
    : ['rejected']
}

export async function getReviewBundle(
  publication: CorrectionPublication,
  signal?: AbortSignal,
) {
  const id = encodeURIComponent(publication.correction_run_id)

  const [summaryRaw, proposalsRaw, historyRaw] = await Promise.all([
    api.get<unknown>(`${prefix}/${id}`, signal),
    api.get<unknown>(`${prefix}/${id}/proposals`, signal),
    api.get<unknown>(`${prefix}/${id}/decisions`, signal),
  ])

  const summary = summarySchema.parse(summaryRaw)
  const proposals = proposalsSchema.parse(proposalsRaw)
  const history = historySchema.parse(historyRaw)

  if (
    summary.correction_run_id !== publication.correction_run_id
    || summary.source !== publication.source
    || summary.batch_id !== publication.batch_id
    || summary.dq_run_id !== publication.dq_run_id
    || summary.manifest_sha256 !== publication.manifest_sha256
    || proposals.correction_run_id !== publication.correction_run_id
    || history.correction_run_id !== publication.correction_run_id
  ) {
    throw new Error('Review identity mismatch')
  }

  if (
    proposals.total !== proposals.proposals.length
    || history.total !== history.decisions.length
    || summary.counts.total !== proposals.total
    || summary.counts.total !== (
      summary.counts.pending
      + summary.counts.approved_pending_apply
      + summary.counts.rejected
      + summary.counts.accepted_risk
    )
  ) {
    throw new Error('Review snapshot changed; refresh required')
  }

  const verified = new Map(
    publication.proposals.map(row => [row.proposal_id, row]),
  )

  const ledgerAgents = proposals.proposals.filter(
    row => row.origin === 'agent',
  )

  if (
    ledgerAgents.length !== verified.size
    || ledgerAgents.some(row => {
      const original = verified.get(row.proposal_id)
      return !original
        || original.proposal_sha256 !== row.proposal_sha256
        || original.operations_sha256 !== row.operations_sha256
        || original.ops_count !== row.ops_count
    })
  ) {
    throw new Error('Review ledger and publication mismatch')
  }

  const statuses = [
    'pending',
    'approved_pending_apply',
    'rejected',
    'accepted_risk',
  ] as const

  if (statuses.some(status =>
    proposals.proposals.filter(
      row => row.review_status === status,
    ).length !== summary.counts[status]
  )) {
    throw new Error('Review status changed; refresh required')
  }

  return { summary, proposals: proposals.proposals, history: history.decisions }
}

export async function getProposalDetail(
  publication: CorrectionPublication,
  row: ReviewRow,
  signal?: AbortSignal,
) {
  const runId = encodeURIComponent(publication.correction_run_id)
  const proposalId = encodeURIComponent(row.proposal_id)

  const result = detailSchema.parse(await api.get<unknown>(
    `/pipelines/correction/published/${runId}/proposals/${proposalId}`,
    signal,
  ))

  const proposal = result.proposal

  if (
    result.correction_run_id !== publication.correction_run_id
    || result.manifest_sha256 !== publication.manifest_sha256
    || result.proposal_sha256 !== row.proposal_sha256
    || proposal.correction_run_id !== publication.correction_run_id
    || proposal.group_id !== row.group_id
    || proposal.source !== publication.source
    || proposal.batch_id !== publication.batch_id
    || proposal.dq_run_id !== publication.dq_run_id
    || proposal.rule_id !== row.rule_id
    || proposal.operation_count !== row.ops_count
    || proposal.ops.length !== row.ops_count
  ) {
    throw new Error('Proposal detail identity mismatch')
  }

  return result
}

export async function recordDecision(
  runId: string,
  proposalId: string,
  body: z.infer<typeof decisionRequestSchema>,
) {
  const request = decisionRequestSchema.parse(body)

  const result = decisionResultSchema.parse(await api.post<unknown>(
    `${prefix}/${encodeURIComponent(runId)}/proposals/${encodeURIComponent(proposalId)}/decisions`,
    request,
  ))

  if (
    result.correction_run_id !== runId
    || result.proposal_id !== proposalId
    || result.decision !== request.decision
  ) {
    throw new Error('Review decision identity mismatch')
  }

  return result
}
