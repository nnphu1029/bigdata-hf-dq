import { api } from '../client'
import { z } from 'zod'
import type { components } from '../generated/distributed'

type Schemas = components['schemas']

export type ProposalList = Schemas['MappingProposalList']
export type ProposalDetail = Schemas['MappingProposalDetail']
export type DatasetDetail = Schemas['MappingDatasetDetail']
export type ApprovalRequest = Schemas['ApprovalRequest']

export type HarmonizationRequest =
  Schemas['api__routers__harmonization__Request'] & {
    retry_run_id?: string
  }

const runSchema = z.object({
  dag_id: z.string(),
  run_id: z.string(),
  state: z.string(),
  reused: z.boolean(),
  execution_mode: z.enum([
    'RESUME_PUBLICATION',
    'VALIDATE_EXISTING',
    'NEW_ATTEMPT',
  ]).optional(),
  status_url: z.string(),
})

const runStatusSchema = z.object({
  dag_id: z.string(),
  dag_run_id: z.string(),
  state: z.string(),
  start_date: z.string().nullable().optional(),
  end_date: z.string().nullable().optional(),
  conf: z.record(z.string(), z.unknown()).nullable().optional(),
})

export type HarmonizationRun = z.infer<typeof runSchema>

function path(...parts: string[]) {
  return parts.map(encodeURIComponent).join('/')
}

export function getProposals(
  source: string,
  batchId: string,
  cursor?: string,
  signal?: AbortSignal,
) {
  const params = new URLSearchParams({ limit: '20' })

  if (cursor) params.set('cursor', cursor)

  return api.get<ProposalList>(
    `/mapping-proposals/${path(source, batchId)}?${params}`,
    signal,
  )
}

export function getProposal(
  source: string,
  batchId: string,
  proposalId: string,
  signal?: AbortSignal,
) {
  return api.get<ProposalDetail>(
    `/mapping-proposals/${path(source, batchId, proposalId)}`,
    signal,
  )
}

export function getDataset(
  source: string,
  batchId: string,
  proposalId: string,
  datasetId: string,
  signal?: AbortSignal,
) {
  return api.get<DatasetDetail>(
    `/mapping-proposals/${path(source, batchId, proposalId)}/datasets/${encodeURIComponent(datasetId)}`,
    signal,
  )
}

export function getDatasetReview(
  source: string,
  batchId: string,
  proposalId: string,
  datasetId: string,
  signal?: AbortSignal,
) {
  return api.get<unknown>(
    `/mapping-review/${path(source, batchId, proposalId)}/datasets/${encodeURIComponent(datasetId)}`,
    signal,
  )
}

export function approveMapping(
  body: ApprovalRequest,
  idempotencyKey: string,
) {
  return api.post<unknown>(
    '/mapping-review/approvals',
    body,
    idempotencyKey,
  )
}

export async function submitHarmonization(
  body: HarmonizationRequest,
  idempotencyKey: string,
) {
  const result = await api.post<unknown>(
    '/pipelines/harmonization',
    body,
    idempotencyKey,
  )

  return runSchema.parse(result)
}

export async function getHarmonizationStatus(
  runId: string,
  signal?: AbortSignal,
) {
  const result = await api.get<unknown>(
    `/pipelines/harmonization/runs/${encodeURIComponent(runId)}`,
    signal,
  )

  return runStatusSchema.parse(result)
}

export function getPublishedSilver(
  source: string,
  batchId: string,
  approvalId: string,
  attemptId: string,
  allowPartial: boolean,
  signal?: AbortSignal,
) {
  return api.get<unknown>(
    `/pipelines/harmonization/published/${path(source, batchId, approvalId, attemptId)}?allow_partial=${allowPartial}`,
    signal,
  )
}

const resultSchema = z.object({
  run_id: z.string(),
  source: z.string(),
  batch_id: z.string(),
  approval_id: z.string(),
  attempt_id: z.string().regex(/^[a-f0-9]{32}$/),
  status: z.literal('PUBLISHED'),
  partial: z.boolean(),
})

export async function getHarmonizationResult(
  runId: string,
  signal?: AbortSignal,
) {
  const result = await api.get<unknown>(
    `/pipelines/harmonization/runs/${encodeURIComponent(runId)}/result`,
    signal,
  )

  return resultSchema.parse(result)
}
