import type { ReactNode } from 'react'
import { describe, expect, it } from 'vitest'
import { renderHook, act } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { useActiveBatch } from '../../src/shared/hooks/use-active-batch'

function Wrapper({ children }: { children: ReactNode }) {
  return (
    <MemoryRouter initialEntries={['/']}>
      {children}
    </MemoryRouter>
  )
}

describe('Active batch context', () => {
  it('selects, preserves and clears batch identity', () => {
    const { result } = renderHook(
      () => useActiveBatch(),
      { wrapper: Wrapper },
    )

    expect(result.current.activeBatch).toBeNull()

    act(() => {
      result.current.selectBatch({
        source: 'synthetic',
        batchId: 'test-batch',
      })
    })

    expect(result.current.batchPath('/quality')).toBe(
      '/quality?source=synthetic&batch=test-batch',
    )

    act(() => result.current.clearBatch())

    expect(result.current.activeBatch).toBeNull()
  })
})
