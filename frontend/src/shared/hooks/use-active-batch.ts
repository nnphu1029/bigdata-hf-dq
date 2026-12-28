import { useSearchParams } from 'react-router-dom'

export interface BatchIdentity {
  source: string
  batchId: string
}

export function useActiveBatch() {
  const [params, setParams] = useSearchParams()

  const source = params.get('source')
  const batchId = params.get('batch')

  const activeBatch: BatchIdentity | null =
    source && batchId ? { source, batchId } : null

  function selectBatch(batch: BatchIdentity) {
    setParams(previous => {
      const next = new URLSearchParams(previous)
      next.set('source', batch.source)
      next.set('batch', batch.batchId)
      return next
    })
  }

  function clearBatch() {
    setParams(previous => {
      const next = new URLSearchParams(previous)
      next.delete('source')
      next.delete('batch')
      return next
    })
  }

  function batchPath(path: string) {
    if (!activeBatch) return path

    const query = new URLSearchParams({
      source: activeBatch.source,
      batch: activeBatch.batchId,
    })

    return `${path}?${query.toString()}`
  }

  return { activeBatch, selectBatch, clearBatch, batchPath }
}
