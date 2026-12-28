import { z } from 'zod'
import { api } from '../client'
import { identitySchema } from './data-quality'

const prefix = '/pipelines/correction'

const hex = z.string().regex(/^[a-f0-9]{32}$/)
const sha = z.string().regex(/^[a-f0-9]{64}$/)
const count = z.number().int().nonnegative()

export const correctionIdentitySchema = identitySchema.extend({
  dq_run_id: hex,
})

export type CorrectionIdentity = z.infer<
  typeof correctionIdentitySchema
>

const registeredSchema = z.object({
  correction_run_id: hex,
  source: z.string(),
  batch_id: hex,
  dq_run_id: hex,
  status: z.string(),
  manifest_sha256: sha,
  created_at: z.string(),
})

const executionSchema = correctionIdentitySchema.extend({
  run_id: z.string(),
  correction_run_id: hex,
  state: z.string(),
  start_date: z.string().nullable().optional(),
  end_date: z.string().nullable().optional(),
})

const historySchema = z.object({
  source: z.string(),
  batch_id: hex,
  registered: z.array(registeredSchema),
  active_registered: z.array(registeredSchema),
  executions: z.array(executionSchema),
  active_executions: z.array(executionSchema),
  total_registered: count,
  total_executions: count,
})

const submitSchema = z.object({
  dag_id: z.string(),
  run_id: z.string(),
  correction_run_id: hex,
  state: z.string(),
  reused: z.boolean(),
})

const statusSchema = z.object({
  dag_run_id: z.string(),
  correction_run_id: hex,
  state: z.string(),
  conf: correctionIdentitySchema.extend({
    correction_run_id: hex,
  }),
})

const proposalSchema = z.object({
  proposal_id: hex,
  group_id: hex,
  rule_id: z.string(),
  origin: z.string(),
  risk: z.string(),
  ops_count: count,
  proposal_sha256: sha,
  operations_sha256: sha,
})

const publicationSchema = z.object({
  correction_run_id: hex,
  source: z.string(),
  batch_id: hex,
  dq_run_id: hex,
  status: z.string(),
  manifest_sha256: sha,
  proposals_sha256: sha,
  allow_partial: z.boolean(),
  total_proposals: count,
  total_operations: count,
  proposals: z.array(proposalSchema),
})

export type CorrectionPublication = z.infer<
  typeof publicationSchema
>

export type RegisteredCorrection = z.infer<typeof registeredSchema>

function path(...parts: string[]) {
  return parts.map(encodeURIComponent).join('/')
}

export async function getCorrectionHistory(
  source: string,
  batchId: string,
  signal?: AbortSignal,
) {
  const result = historySchema.parse(await api.get<unknown>(
    `${prefix}/history/${path(source, batchId)}`,
    signal,
  ))

  if (
    result.source !== source
    || result.batch_id !== batchId
  ) {
    throw new Error('Correction batch identity mismatch')
  }

  const rows = [
    ...result.registered,
    ...result.active_registered,
    ...result.executions,
    ...result.active_executions,
  ]

  if (rows.some(row =>
    row.source !== source || row.batch_id !== batchId
  )) {
    throw new Error('Correction history identity mismatch')
  }

  return result
}

export async function submitCorrection(
  identity: CorrectionIdentity,
  key: string,
) {
  return submitSchema.parse(await api.post<unknown>(
    prefix,
    correctionIdentitySchema.parse(identity),
    key,
  ))
}

export async function getCorrectionStatus(
  runId: string,
  signal?: AbortSignal,
) {
  const result = statusSchema.parse(await api.get<unknown>(
    `${prefix}/runs/${path(runId)}`,
    signal,
  ))

  if (
    result.dag_run_id !== runId
    || result.conf.correction_run_id !== result.correction_run_id
  ) {
    throw new Error('Correction execution identity mismatch')
  }

  return result
}

export async function getCorrectionPublication(
  registered: RegisteredCorrection,
  signal?: AbortSignal,
) {
  const result = publicationSchema.parse(await api.get<unknown>(
    `${prefix}/published/${path(registered.correction_run_id)}`,
    signal,
  ))

  if (
    result.correction_run_id !== registered.correction_run_id
    || result.source !== registered.source
    || result.batch_id !== registered.batch_id
    || result.dq_run_id !== registered.dq_run_id
    || result.manifest_sha256 !== registered.manifest_sha256
  ) {
    throw new Error('Correction publication identity mismatch')
  }

  if (
    result.proposals.length !== result.total_proposals
    || result.proposals.reduce(
      (sum, item) => sum + item.ops_count, 0
    ) !== result.total_operations
  ) {
    throw new Error('Correction publication count mismatch')
  }

  return result
}
