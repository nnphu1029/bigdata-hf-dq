import { describe, it, expect } from 'vitest'

import {
  canStartExecution,
  type LifecycleState,
} from '../../src/api/services/correction-lifecycle'

const id = 'a'.repeat(32)

const base: LifecycleState = {
  correction_run: {
    correction_run_id: id,
    source: 'vn_hospital',
    batch_id: id,
    dq_run_id: id,
    status: 'OPEN',
  },
  approved_count: 1,
  execution: null,
  recheck: null,
  rollback: null,
  attempts: [],
  active_attempts: [],
}

describe('Correction execution policy', () => {
  it('requires one approved proposal', () => {
    expect(canStartExecution(base)).toBe(true)
    expect(canStartExecution({ ...base, approved_count: 0 }))
      .toBe(false)
    expect(canStartExecution({ ...base, approved_count: 2 }))
      .toBe(false)
  })

  it('blocks execution for closed or non-open runs', () => {
    for (const status of [
      'CLOSED',
      'RUNNING',
      'APPLIED_RECHECK_REQUIRED',
      'NEEDS_RECONCILE',
    ]) {
      expect(canStartExecution({
        ...base,
        correction_run: { ...base.correction_run, status },
      })).toBe(false)
    }
  })

  it('blocks blind retries of previous executions', () => {
    expect(canStartExecution({
      ...base,
      attempts: [{
        run_id: 'previous-run',
        correction_run_id: id,
        state: 'failed',
        allow_partial: true,
      }],
    })).toBe(false)
  })
})
