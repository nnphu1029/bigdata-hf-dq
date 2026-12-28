import { describe, expect, it, afterEach } from 'vitest'
import { useIngestionStore } from '../../src/stores/ingestion'

afterEach(() => {
  useIngestionStore.getState().setRun(null)
  sessionStorage.clear()
})

describe('Ingestion job state', () => {
  it('retains the submitted run identity', () => {
    useIngestionStore.getState().setRun({
      dag_id: 'ingestion',
      run_id: 'test-run',
      source: 'vn_hospital',
      batch_id: 'a'.repeat(32),
      phase: 'bronze',
      mode: 'heuristic',
      state: 'queued',
      reused: false,
      status_url: '/test',
    })

    expect(
      useIngestionStore.getState().run?.run_id,
    ).toBe('test-run')
  })

  it('clears the tracked run', () => {
    useIngestionStore.getState().setRun(null)
    expect(useIngestionStore.getState().run).toBeNull()
  })
})
