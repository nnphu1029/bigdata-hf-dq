import {
  useMutation,
  useQuery,
} from '@tanstack/react-query'

import {
  submitIngestion,
  uploadFiles,
  getPipelineStatus,
  type IngestionRequest,
} from '../services/ingestion'

export function useUploadFiles() {
  return useMutation({
    mutationFn: ({
      source,
      files,
    }: {
      source: string
      files: File[]
    }) => uploadFiles(source, files),

    retry: false,
  })
}

export function useSubmitIngestion() {
  return useMutation({
    mutationFn: ({
      body,
      idempotencyKey,
    }: {
      body: IngestionRequest
      idempotencyKey: string
    }) => submitIngestion(body, idempotencyKey),

    retry: false,
  })
}

export function usePipelineStatus(
  dagId: string,
  runId: string,
) {
  return useQuery({
    queryKey: ['pipelines', dagId, runId],

    queryFn: ({ signal }) =>
      getPipelineStatus(dagId, runId, signal),

    enabled: Boolean(dagId && runId),

    staleTime: 3000,

    refetchInterval: query => {
      const data = query.state.data

      if (data?.terminal) return false

      if (query.state.status === 'error') {
        return 30000
      }

      return Math.max(
        1000,
        (data?.poll_after_seconds ?? 5) * 1000,
      )
    },

    refetchIntervalInBackground: false,
  })
}
