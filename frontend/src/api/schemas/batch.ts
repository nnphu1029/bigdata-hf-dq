import { z } from 'zod'

export const batchSchema = z.object({
  batch_id: z.string(),
  source: z.string(),
  status: z.string(),
  created_at: z.string(),
  format: z.string(),
  file_count: z.number().int().nonnegative(),
  total_records: z.number().int().nonnegative().nullable(),
  size_bytes: z.number().int().nonnegative(),
})

export const batchListSchema = z.object({
  total: z.number().int().nonnegative(),
  batches: z.array(batchSchema),
})

export type Batch = z.infer<typeof batchSchema>
export type BatchList = z.infer<typeof batchListSchema>
