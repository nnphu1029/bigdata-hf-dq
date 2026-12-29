import { z } from 'zod'
import { api } from '../client'

const prefix = '/pipelines/data-quality'
const hex = z.string().regex(/^[a-f0-9]{32}$/)
const count = z.number().int().nonnegative()

export const identitySchema = z.object({
  source: z.string().regex(/^[A-Za-z0-9_-]{1,128}$/),
  batch_id: hex,
  approval_id: hex,
  attempt_id: hex,
  allow_partial: z.boolean(),
})

export type DQIdentity = z.infer<typeof identitySchema>

const inputSchema = identitySchema.extend({
  status: z.literal('VERIFIED'),
  partial: z.boolean(),
  publication_sha256: z.string(),
  input_counts: z.record(z.string(), count),
  record_quarantine_count: count,
})

const runSchema = z.object({
  dag_id: z.string(),
  run_id: z.string(),
  dq_run_id: hex,
  state: z.string(),
  reused: z.boolean(),
})

const executionSchema = identitySchema.extend({
  run_id: z.string(),
  dq_run_id: hex,
  state: z.string(),
  start_date: z.string().nullable().optional(),
  end_date: z.string().nullable().optional(),
})

export type DQExecution = z.infer<typeof executionSchema>

const historySchema = z.object({
  total: count,
  active_count: count,
  active: z.array(executionSchema),
  latest: executionSchema.nullable(),
  executions: z.array(executionSchema),
})

const statusSchema = z.object({
  dag_run_id: z.string(),
  state: z.string(),
  dq_run_id: hex,
  conf: identitySchema.extend({
    dq_run_id: hex,
  }),
  start_date: z.string().nullable().optional(),
  end_date: z.string().nullable().optional(),
})

const summarySchema = z.object({
  total_people: count,
  affected_people: count,
  clean_people: count,
  dq_score_pct: z.number().min(0).max(100),
  total_records: count,
  affected_records: count,
  total_issues: count,
  open_issues: count,
  issue_groups: count,
  population_issues: count,
  record_quarantine_count: count,
  score_method: z.literal('CLEAN_PATIENT_RATIO_V1'),
})

const manifestSchema = identitySchema.omit({
  allow_partial: true,
}).extend({
  status: z.literal('PUBLISHED'),
  dq_run_id: hex,
  publication_sha256: z.string(),
  partial: z.boolean(),
  validation_checks: count,
  detector_counts: z.record(z.string(), count),
  summary: summarySchema,
  artifacts: z.record(z.string(), z.object({
    rows: count,
    version: count,
    format: z.literal('delta'),
  })),
  models: z.record(z.string(), z.unknown()),
})

export type DQManifest = z.infer<typeof manifestSchema>

function path(...parts: string[]) {
  return parts.map(encodeURIComponent).join('/')
}

function identityPath(id: DQIdentity) {
  return path(
    id.source, id.batch_id,
    id.approval_id, id.attempt_id,
  )
}

export function sameSnapshot(a: DQIdentity, b: DQIdentity) {
  return a.source === b.source
    && a.batch_id === b.batch_id
    && a.approval_id === b.approval_id
    && a.attempt_id === b.attempt_id
    && a.allow_partial === b.allow_partial
}

export async function verifyDQInput(
  id: DQIdentity, signal?: AbortSignal,
) {
  const result = inputSchema.parse(await api.get<unknown>(
    `${prefix}/input/${identityPath(id)}?allow_partial=${id.allow_partial}`,
    signal,
  ))

  if (!sameSnapshot(id, result)) {
    throw new Error('Silver identity mismatch')
  }

  return result
}

export async function getDQHistory(
  source: string, batchId: string, signal?: AbortSignal,
) {
  return historySchema.parse(await api.get<unknown>(
    `${prefix}/history/${path(source, batchId)}`, signal,
  ))
}

export async function submitDQ(
  id: DQIdentity, key: string,
) {
  return runSchema.parse(await api.post<unknown>(
    prefix, identitySchema.parse(id), key,
  ))
}

export async function getDQStatus(
  runId: string, signal?: AbortSignal,
) {
  return statusSchema.parse(await api.get<unknown>(
    `${prefix}/runs/${path(runId)}`, signal,
  ))
}

export async function getDQManifest(
  id: DQIdentity, dqRunId: string, signal?: AbortSignal,
) {
  const result = manifestSchema.parse(await api.get<unknown>(
    `${prefix}/published/${identityPath(id)}/${path(dqRunId)}?allow_partial=${id.allow_partial}`,
    signal,
  ))

  if (
    !sameSnapshot(id, {
      ...result,
      allow_partial: id.allow_partial,
    })
    || result.dq_run_id !== dqRunId
    || (result.partial && !id.allow_partial)
  ) {
    throw new Error('DQ publication identity mismatch')
  }

  return result
}


const currentRevisionSchema = z.discriminatedUnion('status', [
  z.object({ status: z.literal('NO_REVIEW') }),
  z.object({ status: z.literal('TRANSITIONING') }),
  z.object({
    status: z.literal('VERIFIED'),
    dq_run_id: hex,
    manifest_sha256: z.string().regex(/^[a-f0-9]{64}$/),
  }),
])

export async function getCurrentDQRevision(
  source: string, batchId: string, signal?: AbortSignal,
) {
  return currentRevisionSchema.parse(
    await api.get<unknown>(
      `${prefix}/current/${path(source, batchId)}`,
      signal,
    ),
  )
}

export async function getDQRevisionManifest(
  id: DQIdentity,
  dqRunId: string,
  expectedSha: string,
  signal?: AbortSignal,
) {
  const result = z.object({
    manifest: manifestSchema,
    manifest_sha256: z.string(),
  }).parse(await api.get<unknown>(
    `${prefix}/revision/${identityPath(id)}/${path(dqRunId)}?allow_partial=${id.allow_partial}`,
    signal,
  ))

  const m = result.manifest

  if (
    !sameSnapshot(id, {
      ...m,
      allow_partial: id.allow_partial,
    })
    || m.dq_run_id !== dqRunId
    || result.manifest_sha256 !== expectedSha
    || (m.partial && !id.allow_partial)
  ) {
    throw new Error('DQ revision verification failed')
  }

  return result
}
