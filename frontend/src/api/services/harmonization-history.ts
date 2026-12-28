import { z } from 'zod'
import { api } from '../client'

const hexId = z.string().regex(/^[a-f0-9]{32}$/)

const approvalSchema = z.object({
  source: z.string(),
  batch_id: hexId,
  approval_id: hexId,
  batch_proposal_id: hexId,
  status: z.literal('APPROVED'),
  published: z.literal(true),
  dataset_count: z.number().int().positive(),
  published_at: z.string(),
  reviewer: z.string(),
  reviewed_at: z.string(),
  reason_code: z.string(),
})

const approvalHistorySchema = z.object({
  source: z.string(),
  batch_id: hexId,
  total: z.number().int().nonnegative(),
  approvals: z.array(approvalSchema),
})

const executionSchema = z.object({
  dag_id: z.string(),
  run_id: z.string(),
  state: z.string(),
  reused: z.boolean(),
  execution_mode: z.enum([
    'RESUME_PUBLICATION',
    'VALIDATE_EXISTING',
    'NEW_ATTEMPT',
  ]),
  status_url: z.string(),
  allow_partial: z.boolean(),
  start_date: z.string().nullable(),
  end_date: z.string().nullable(),
  run_after: z.string().nullable(),
})

const executionHistorySchema = z.object({
  source: z.string(),
  batch_id: hexId,
  approval_id: hexId,
  total: z.number().int().nonnegative(),
  active_count: z.number().int().nonnegative(),
  latest: executionSchema.nullable(),
  active: z.array(executionSchema),
  executions: z.array(executionSchema),
})

export type HistoricalApproval = z.infer<typeof approvalSchema>
export type HistoricalExecution = z.infer<typeof executionSchema>

export async function getApprovalHistory(
  source: string,
  batchId: string,
  signal?: AbortSignal,
) {
  const data = approvalHistorySchema.parse(
    await api.get(
      `/mapping-review/approvals/${encodeURIComponent(source)}/${batchId}`,
      signal,
    ),
  )

  if (
    data.source !== source ||
    data.batch_id !== batchId ||
    data.total !== data.approvals.length ||
    data.approvals.some(item =>
      item.source !== source || item.batch_id !== batchId
    )
  ) {
    throw new Error('Approval history identity mismatch')
  }

  return data
}

export async function getExecutionHistory(
  source: string,
  batchId: string,
  approvalId: string,
  signal?: AbortSignal,
) {
  const data = executionHistorySchema.parse(
    await api.get(
      `/pipelines/harmonization/history/${encodeURIComponent(source)}/${batchId}/${approvalId}`,
      signal,
    ),
  )

  if (
    data.source !== source ||
    data.batch_id !== batchId ||
    data.approval_id !== approvalId ||
    data.total !== data.executions.length ||
    data.active_count !== data.active.length
  ) {
    throw new Error('Execution history identity mismatch')
  }

  return data
}
