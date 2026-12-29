import { z } from 'zod'
import { api } from '../client'

const prefix = '/pipelines/gold'
const hex = z.string().regex(/^[a-f0-9]{32}$/)
const sha = z.string().regex(/^[a-f0-9]{64}$/)
const count = z.number().int().nonnegative()
const threshold = z.number().int().min(1).max(100)

export const GOLD_DAG = 'medharmoniq_gold_pipeline'

export const assessmentSchema = z.object({
  assessment_id: hex,
  source: z.string(),
  batch_id: hex,
  dq_run_id: hex,
  correction_run_id: hex,
  total_people: count,
  eligible_people: count,
  excluded_people: count,
  population_errors: count,
  threshold,
  percent: z.number().min(0).max(100),
  passed: z.boolean(),
  release_ready: z.boolean(),
  release_blockers: z.array(z.string()),
  pending_edits: count.nullable(),
  review_status: z.string(),
  partial: z.boolean(),
  allow_partial: z.boolean(),
  status: z.literal('ASSESSED'),
  cdm_mutations: z.literal(0),
})

const assessmentResultSchema = z.object({
  assessment: assessmentSchema,
  assessment_sha256: sha,
})

export type GoldAssessment = z.infer<
  typeof assessmentResultSchema
>

const releaseSchema = z.object({
  release_id: hex,
  source: z.string(),
  batch_id: hex,
  dq_run_id: hex,
  threshold,
  person_count: count,
  reviewer: z.string(),
  status: z.enum([
    'PLANNED',
    'RUNNING',
    'PUBLISHED',
    'FAILED',
    'NEEDS_RECONCILE',
  ]),
  manifest_key: z.string().nullable(),
  manifest_sha256: sha.nullable(),
  created_at: z.string().nullable(),
  finished_at: z.string().nullable(),
})

export type GoldRelease = z.infer<typeof releaseSchema>

const submissionSchema = z.object({
  dag_id: z.literal(GOLD_DAG),
  mode: z.enum(['assess', 'approve', 'execute']),
  run_id: z.string(),
  state: z.string(),
  reused: z.boolean(),
  assessment_id: hex.optional(),
  release_id: hex.optional(),
})

export type GoldSubmission = z.infer<
  typeof submissionSchema
>

export async function assessGold(
  source: string,
  batchId: string,
  value: number,
  allowPartial: boolean,
  key: string,
) {
  const result = submissionSchema.parse(
    await api.post<unknown>(`${prefix}/assess`, {
      source,
      batch_id: hex.parse(batchId),
      threshold: threshold.parse(value),
      allow_partial: allowPartial,
    }, key),
  )

  if (result.mode !== 'assess' || !result.assessment_id) {
    throw new Error('Invalid Gold assessment submission')
  }

  return result
}

export async function getGoldAssessment(
  source: string,
  batchId: string,
  assessmentId: string,
  signal?: AbortSignal,
) {
  const result = assessmentResultSchema.parse(
    await api.get<unknown>(
      `${prefix}/assessments/${hex.parse(batchId)}/${hex.parse(assessmentId)}`,
      signal,
    ),
  )

  const a = result.assessment

  if (
    a.source !== source ||
    a.batch_id !== batchId ||
    a.assessment_id !== assessmentId ||
    a.eligible_people + a.excluded_people !== a.total_people
  ) {
    throw new Error('Gold assessment identity mismatch')
  }

  return result
}

export function canApproveGold(result: GoldAssessment) {
  const a = result.assessment

  return (
    a.passed &&
    a.release_ready &&
    a.release_blockers.length === 0 &&
    a.review_status === 'OPEN' &&
    a.pending_edits === 0 &&
    a.population_errors === 0 &&
    a.eligible_people > 0 &&
    (!a.partial || a.allow_partial)
  )
}

export async function approveGold(
  result: GoldAssessment,
  reviewer: string,
  reason: string,
  confirmed: boolean,
  acceptPartial: boolean,
  key: string,
) {
  const a = result.assessment

  if (
    !canApproveGold(result) ||
    !confirmed ||
    !reviewer.trim() ||
    reviewer.trim().length > 128 ||
    reason.trim().length < 8 ||
    reason.trim().length > 2000 ||
    (a.partial && !acceptPartial)
  ) {
    throw new Error('Gold approval requirements not satisfied')
  }

  const response = submissionSchema.parse(
    await api.post<unknown>(`${prefix}/approve`, {
      batch_id: a.batch_id,
      assessment_id: a.assessment_id,
      assessment_sha256: result.assessment_sha256,
      reviewer: reviewer.trim(),
      reason: reason.trim(),
      confirmed,
      expected_count: a.eligible_people,
      expected_threshold: a.threshold,
      accept_partial: acceptPartial,
    }, key),
  )

  if (response.mode !== 'approve' || !response.release_id) {
    throw new Error('Invalid Gold approval submission')
  }

  return response
}

export async function executeGold(
  releaseId: string,
  key: string,
) {
  const result = submissionSchema.parse(
    await api.post<unknown>(`${prefix}/execute`, {
      release_id: hex.parse(releaseId),
    }, key),
  )

  if (
    result.mode !== 'execute' ||
    result.release_id !== releaseId
  ) {
    throw new Error('Gold execution identity mismatch')
  }

  return result
}

export async function getGoldRun(
  runId: string,
  signal?: AbortSignal,
) {
  const result = z.object({
    dag_id: z.literal(GOLD_DAG),
    dag_run_id: z.string(),
    state: z.string(),
    start_date: z.string().nullable(),
    end_date: z.string().nullable(),
  }).parse(await api.get<unknown>(
    `${prefix}/runs/${encodeURIComponent(runId)}`,
    signal,
  ))

  if (result.dag_run_id !== runId) {
    throw new Error('Gold run identity mismatch')
  }

  return result
}

export async function getGoldRelease(
  releaseId: string,
  signal?: AbortSignal,
) {
  const result = releaseSchema.parse(
    await api.get<unknown>(
      `${prefix}/releases/${hex.parse(releaseId)}`,
      signal,
    ),
  )

  if (result.release_id !== releaseId) {
    throw new Error('Gold release identity mismatch')
  }

  return result
}

export async function getGoldManifest(
  release: GoldRelease,
  signal?: AbortSignal,
) {
  if (release.status !== 'PUBLISHED') {
    throw new Error('Gold release is not published')
  }

  const result = z.object({
    release_id: hex,
    source: z.string(),
    batch_id: hex,
    dq_run_id: hex,
    eligible_people: count,
  }).passthrough().parse(await api.get<unknown>(
    `${prefix}/releases/${release.release_id}/manifest`,
    signal,
  ))

  if (
    result.release_id !== release.release_id ||
    result.source !== release.source ||
    result.batch_id !== release.batch_id ||
    result.dq_run_id !== release.dq_run_id ||
    result.eligible_people !== release.person_count
  ) {
    throw new Error('Gold manifest identity mismatch')
  }

  return result
}

export async function getGoldHistory(
  source: string,
  batchId: string,
  offset = 0,
  signal?: AbortSignal,
) {
  const result = z.object({
    source: z.string(),
    batch_id: hex,
    releases: z.array(releaseSchema),
    has_more: z.boolean(),
  }).parse(await api.get<unknown>(
    `${prefix}/history/${encodeURIComponent(source)}/${hex.parse(batchId)}?limit=50&offset=${offset}`,
    signal,
  ))

  if (
    result.source !== source ||
    result.batch_id !== batchId ||
    result.releases.some(r =>
      r.source !== source || r.batch_id !== batchId
    )
  ) {
    throw new Error('Gold history identity mismatch')
  }

  return result
}

const recoverySchema = z.object({
  source: z.string(),
  batch_id: hex,
  complete: z.boolean(),
  active: z.array(submissionSchema),
  latest_assessment: submissionSchema.nullable(),
  latest_release: releaseSchema.nullable(),
})

export type GoldRecovery = z.infer<typeof recoverySchema>

export async function getGoldRecovery(
  source: string,
  batchId: string,
  signal?: AbortSignal,
) {
  const result = recoverySchema.parse(
    await api.get<unknown>(
      `${prefix}/recovery/${encodeURIComponent(source)}/${hex.parse(batchId)}`,
      signal,
    ),
  )

  if (
    result.source !== source ||
    result.batch_id !== batchId ||
    (result.latest_release && (
      result.latest_release.source !== source ||
      result.latest_release.batch_id !== batchId
    )) ||
    (result.latest_assessment && (
      result.latest_assessment.mode !== 'assess' ||
      result.latest_assessment.state !== 'success' ||
      !result.latest_assessment.assessment_id
    )) ||
    result.active.some(run =>
      !['queued', 'running'].includes(run.state) ||
      (run.mode === 'assess'
        ? !run.assessment_id
        : !run.release_id)
    )
  ) {
    throw new Error('Gold recovery identity mismatch')
  }

  return result
}
