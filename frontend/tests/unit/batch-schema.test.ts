import { describe, expect, it } from 'vitest'
import { batchListSchema } from '../../src/api/schemas/batch'

const batch = {
  batch_id: 'a'.repeat(32),
  source: 'synthetic',
  status: 'ready',
  created_at: '2026-12-28T10:00:00Z',
  format: 'csv',
  file_count: 3,
  total_records: 1000,
  size_bytes: 2048,
}

describe('Batch response validation', () => {
  it('accepts valid batch metadata', () => {
    expect(batchListSchema.parse({
      total: 1,
      batches: [batch],
    }).batches).toHaveLength(1)
  })

  it('accepts an empty batch list', () => {
    expect(batchListSchema.parse({
      total: 0,
      batches: [],
    }).total).toBe(0)
  })

  it('rejects negative record counts', () => {
    expect(batchListSchema.safeParse({
      total: 1,
      batches: [{ ...batch, total_records: -1 }],
    }).success).toBe(false)
  })

  it('rejects missing metadata', () => {
    expect(batchListSchema.safeParse({
      total: 1,
      batches: [{ batch_id: batch.batch_id }],
    }).success).toBe(false)
  })
})

it('accepts unknown record counts', () => {
  const result = batchListSchema.parse({
    total: 1,
    batches: [{ ...batch, total_records: null }],
  })

  expect(result.batches[0].total_records).toBeNull()
})
