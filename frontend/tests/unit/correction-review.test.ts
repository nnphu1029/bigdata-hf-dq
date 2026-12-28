import { describe, expect, it } from 'vitest'
import {
  allowedDecisions,
  type ReviewRow,
} from '../../src/api/services/correction-review'

const row: ReviewRow = {
  proposal_id: 'a'.repeat(32),
  group_id: 'a'.repeat(32),
  rule_id: 'RULE_TEST',
  origin: 'agent',
  risk: 'high',
  ops_count: 2,
  proposal_sha256: 'b'.repeat(64),
  operations_sha256: 'c'.repeat(64),
  review_status: 'pending',
  reviewer: null,
  reviewed_at: null,
}

describe('Correction review policy', () => {
  it('permits approval for executable proposals', () => {
    expect(allowedDecisions(row, 0)).toEqual([
      'approved_pending_apply', 'rejected',
    ])
  })

  it('blocks a second pending approval', () => {
    expect(allowedDecisions(row, 1)).toEqual(['rejected'])
  })

  it('permits accepted risk only without operations', () => {
    expect(allowedDecisions({ ...row, ops_count: 0 }, 0))
      .toEqual(['rejected', 'accepted_risk'])
  })

  it('disallows another decision for reviewed proposals', () => {
    expect(allowedDecisions({
      ...row,
      review_status: 'rejected',
    }, 0)).toEqual([])
  })

  it('does not review manual proposals using the agent API', () => {
    expect(allowedDecisions({
      ...row,
      origin: 'manual',
    }, 0)).toEqual([])
  })
})
