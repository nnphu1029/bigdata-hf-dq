import { z } from 'zod'
import { api } from '@/api/client'

const count = z.number().int().nonnegative()
const id = z.string().regex(/^[0-9a-f]{32}$/)

const findingSchema = z.object({
  issue_id: id,
  group_id: id,
  engine: z.string(),
  category: z.string(),
  issue_type: z.string(),
  rule_id: z.string(),
  severity: z.string(),
  scope: z.string(),
  table_name: z.string(),
  record_id: z.string().nullable(),
  person_id: z.number().int().nullable(),
  event_timestamp: z.string().nullable(),
  detected_at: z.string(),
})

const detailSchema = findingSchema.extend({
  dq_run_id: id,
  evidence_json: z.record(z.string(), z.unknown()),
})

const groupSchema = z.object({
  group_id: id,
  engine: z.string(),
  category: z.string(),
  issue_type: z.string(),
  rule_id: z.string(),
  severity: z.string(),
  table_name: z.string(),
  issue_count: count,
  person_count: count,
  sample_issue_id: id,
})

const tableMetricSchema = z.object({
  table_name: z.string(),
  total_records: count,
  affected_records: count,
  clean_records: count,
  affected_rate_pct: z.number().min(0).max(100),
})

const summarySchema = z.object({
  dq_run_id: id,
  source: z.string(),
  batch_id: id,
  approval_id: id,
  attempt_id: id,
  publication_sha256: z.string(),
  manifest_sha256: z.string(),
  partial: z.boolean(),
  summary: z.record(z.string(), z.unknown()),
  detector_counts: z.record(z.string(), z.number()),
  synchronized_at: z.string(),
})

const pagination = z.object({
  dq_run_id: id,
  total: count,
  limit: count,
  offset: count,
})

const findingsSchema = pagination.extend({
  items: z.array(findingSchema),
})

const groupsSchema = pagination.extend({
  items: z.array(groupSchema),
})

const metricsSchema = z.object({
  dq_run_id: id,
  items: z.array(tableMetricSchema),
})

export type DQFinding = z.infer<typeof findingSchema>
export type DQFindingDetail = z.infer<typeof detailSchema>
export type DQIssueGroup = z.infer<typeof groupSchema>
export type DQTableMetric = z.infer<typeof tableMetricSchema>

export interface FindingFilters {
  limit?: number
  offset?: number
  engine?: string
  severity?: string
  table_name?: string
  group_id?: string
  rule_id?: string
  scope?: string
}

function base(runId: string) {
  return `/serving/${id.parse(runId)}`
}

function verifyRun<T extends { dq_run_id: string }>(
  data: T,
  runId: string,
): T {
  if (data.dq_run_id !== runId) {
    throw new Error('DQ serving identity mismatch')
  }
  return data
}

export async function getServingSummary(
  runId: string,
  signal?: AbortSignal,
) {
  return verifyRun(
    summarySchema.parse(
      await api.get(`${base(runId)}/summary`, signal),
    ),
    runId,
  )
}

export async function getServingFindings(
  runId: string,
  filters: FindingFilters,
  signal?: AbortSignal,
) {
  const params = new URLSearchParams()

  for (const [key, value] of Object.entries(filters)) {
    if (value !== undefined && value !== '') {
      params.set(key, String(value))
    }
  }

  return verifyRun(
    findingsSchema.parse(
      await api.get(
        `${base(runId)}/findings?${params}`,
        signal,
      ),
    ),
    runId,
  )
}

export async function getServingFinding(
  runId: string,
  issueId: string,
  signal?: AbortSignal,
) {
  const result = verifyRun(
    detailSchema.parse(
      await api.get(
        `${base(runId)}/findings/${id.parse(issueId)}`,
        signal,
      ),
    ),
    runId,
  )

  if (result.issue_id !== issueId) {
    throw new Error('DQ finding identity mismatch')
  }

  return result
}

export async function getServingGroups(
  runId: string,
  limit = 50,
  offset = 0,
  signal?: AbortSignal,
) {
  return verifyRun(
    groupsSchema.parse(
      await api.get(
        `${base(runId)}/groups?limit=${limit}&offset=${offset}`,
        signal,
      ),
    ),
    runId,
  )
}

export async function getServingTableMetrics(
  runId: string,
  signal?: AbortSignal,
) {
  return verifyRun(
    metricsSchema.parse(
      await api.get(
        `${base(runId)}/table-metrics`,
        signal,
      ),
    ),
    runId,
  )
}
