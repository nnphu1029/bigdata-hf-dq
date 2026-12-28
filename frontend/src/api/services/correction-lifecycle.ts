import { z } from 'zod'
import { api } from '../client'

const prefix = '/correction-lifecycle'
const hex = z.string().regex(/^[a-f0-9]{32}$/)
const sha = z.string().regex(/^[a-f0-9]{64}$/)
const count = z.number().int().nonnegative()

const attemptSchema = z.object({
  run_id: z.string(),
  mode: z.enum(['execute', 'rollback', 'successor']),
  correction_run_id: hex,
  state: z.string(),
  allow_partial: z.boolean(),
  start_date: z.string().nullable().optional(),
  end_date: z.string().nullable().optional(),
})

const executionSchema = z.object({
  execution_id: hex,
  correction_run_id: hex,
  proposal_id: z.string(),
  operation_count: count,
  status: z.string(),
  run_status: z.string(),
  result_manifest_sha256: sha.nullable(),
})

const recheckSchema = z.object({
  dq_run_id: hex,
  manifest_sha256: sha,
  comparison_sha256: sha,
  verified_at: z.string().nullable(),
})

const lifecycleSchema = z.object({
  correction_run: z.object({
    correction_run_id: hex,
    source: z.string(),
    batch_id: hex,
    dq_run_id: hex,
    status: z.string(),
  }),
  approved_count: count,
  execution: executionSchema.nullable(),
  recheck: recheckSchema.nullable(),
  rollback: z.object({
    rollback_id: hex,
    status: z.string(),
  }).nullable(),
  attempts: z.array(attemptSchema),
  active_attempts: z.array(attemptSchema),
})

export type LifecycleState = z.infer<typeof lifecycleSchema>

const executeResponseSchema = z.object({
  mode: z.literal('execute'),
  run_id: z.string(),
  dag_id: z.string(),
  airflow: z.object({
    reused: z.boolean(),
    run: z.object({
      dag_run_id: z.string(),
      state: z.string(),
      conf: z.object({
        mode: z.literal('execute'),
        correction_run_id: hex,
        allow_partial: z.boolean(),
      }),
    }),
  }),
})

const metricsSchema = z.object({
  total_records: count,
  total_issues: count,
  issue_groups: count,
  total_people: count,
  affected_people: count,
  clean_people: count,
  dq_score_pct: z.number().min(0).max(100),
})

const comparisonSchema = z.object({
  status: z.literal('VERIFIED'),
  execution_id: hex,
  dq_run_id: hex,
  before_dq_run_id: hex,
  manifest_sha256: sha,
  comparison_sha256: sha,
  before: metricsSchema,
  after: metricsSchema,
  before_detector_counts: z.record(z.string(), count),
  after_detector_counts: z.record(z.string(), count),
  target_rule: z.string(),
  regressed_rules: count,
  rules: z.array(z.object({
    rule_id: z.string(),
    before: count,
    after: count,
    reduction: count,
  })),
})

export function canStartExecution(
  state: LifecycleState,
): boolean {
  return (
    state.correction_run.status === 'OPEN'
    && state.approved_count === 1
    && state.execution === null
    && state.attempts.length === 0
    && state.active_attempts.length === 0
  )
}

export async function getLifecycleState(
  runId: string,
  signal?: AbortSignal,
) {
  const result = lifecycleSchema.parse(await api.get<unknown>(
    `${prefix}/correction-runs/${encodeURIComponent(runId)}`,
    signal,
  ))

  if (
    result.correction_run.correction_run_id !== runId
    || (
      result.execution !== null
      && result.execution.correction_run_id !== runId
    )
    || [...result.attempts, ...result.active_attempts].some(
      attempt => attempt.correction_run_id !== runId,
    )
    || (result.recheck !== null && result.execution === null)
  ) {
    throw new Error('Correction lifecycle identity mismatch')
  }

  return result
}

export async function executeCorrection(
  runId: string,
  allowPartial: boolean,
) {
  const result = executeResponseSchema.parse(await api.post<unknown>(
    `${prefix}/execute`,
    {
      correction_run_id: runId,
      allow_partial: allowPartial,
    },
    `v9_execute_${runId}`,
  ))

  if (
    result.airflow.run.dag_run_id !== result.run_id
    || result.airflow.run.conf.correction_run_id !== runId
    || result.airflow.run.conf.allow_partial !== allowPartial
  ) {
    throw new Error('Execution submission identity mismatch')
  }

  return result
}

export async function getCorrectionComparison(
  executionId: string,
  recheck: z.infer<typeof recheckSchema>,
  signal?: AbortSignal,
) {
  const result = comparisonSchema.parse(await api.get<unknown>(
    `${prefix}/executions/${encodeURIComponent(executionId)}/comparison`,
    signal,
  ))

  if (
    result.execution_id !== executionId
    || result.dq_run_id !== recheck.dq_run_id
    || result.manifest_sha256 !== recheck.manifest_sha256
    || result.comparison_sha256 !== recheck.comparison_sha256
    || result.rules.length !== 33
    || new Set(result.rules.map(row => row.rule_id)).size !== 33
    || result.regressed_rules !== 0
    || result.rules.some(
      row => row.after > row.before
        || row.reduction !== row.before - row.after,
    )
  ) {
    throw new Error('DQ comparison identity mismatch')
  }

  return result
}


export async function submitLifecycleAction(
  mode: 'rollback' | 'successor',
  executionId: string,
  allowPartial: boolean,
  reviewer: string,
  reason: string,
) {
  hex.parse(executionId)

  const body = mode === 'rollback'
    ? {
        execution_id: executionId,
        reviewer: reviewer.trim(),
        reason: reason.trim(),
        confirm: true,
      }
    : {
        execution_id: executionId,
        allow_partial: allowPartial,
      }

  const schema = z.object({
    mode: z.literal(mode),
    run_id: z.string(),
    dag_id: z.string(),
    airflow: z.object({
      run: z.object({
        dag_run_id: z.string(),
        state: z.string(),
        conf: z.object({
          mode: z.literal(mode),
          execution_id: hex,
        }),
      }),
    }),
  })

  const result = schema.parse(await api.post<unknown>(
    `${prefix}/${mode}`,
    body,
    `v9_${mode}_${executionId}`,
  ))

  if (
    result.airflow.run.dag_run_id !== result.run_id
    || result.airflow.run.conf.execution_id !== executionId
  ) {
    throw new Error('Lifecycle submission identity mismatch')
  }

  return result
}
