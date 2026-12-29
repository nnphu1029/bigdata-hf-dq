import { api } from '../client'
import { z } from 'zod'
import type { components } from '../generated/distributed'

export type IngestionRequest =
  components['schemas']['IngestionRequest'] & {
    rates?: Record<string, number>
  }

export type IngestionResponse =
  components['schemas']['IngestionResponse']

export type PipelineStatus =
  components['schemas']['PipelineStatusResponse']

const uploadResponseSchema = z.object({
  source: z.string(),
  batch_id: z.string().regex(/^[a-f0-9]{32}$/),
})

export async function uploadFiles(
  source: string,
  files: File[],
  signal?: AbortSignal,
) {
  const form = new FormData()

  form.append('source', source)

  for (const file of files) {
    form.append('files', file)
  }

  const response = await api.upload(
    '/uploads',
    form,
    signal,
  )

  return uploadResponseSchema.parse(response)
}

export function submitIngestion(
  body: IngestionRequest,
  idempotencyKey: string,
) {
  return api.post<IngestionResponse>(
    '/pipelines/ingestion',
    body,
    idempotencyKey,
  )
}

export function getPipelineStatus(
  dagId: string,
  runId: string,
  signal?: AbortSignal,
) {
  return api.get<PipelineStatus>(
    `/pipelines/${encodeURIComponent(dagId)}/${encodeURIComponent(runId)}`,
    signal,
  )
}
