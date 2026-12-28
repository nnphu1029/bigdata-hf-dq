import { useTranslation } from 'react-i18next'
import { Database } from 'lucide-react'
import { Link } from 'react-router-dom'
import { useActiveBatch } from '../hooks/use-active-batch'
import { useBatchDetail } from '../../api/hooks/use-batches'

export function ActiveBatchStatus() {
  const { t } = useTranslation()
  const { activeBatch, batchPath } = useActiveBatch()

  const query = useBatchDetail(
    activeBatch?.source ?? '',
    activeBatch?.batchId ?? '',
  )

  const status = !activeBatch
    ? t('No active batch')
    : query.isError
      ? t('Batch unavailable')
      : query.isPending
        ? t('Verifying batch...')
        : `${activeBatch.source} / ${activeBatch.batchId.slice(0, 8)}`

  return (
    <Link
      to={batchPath('/batches')}
      title={activeBatch?.batchId}
      className="flex items-center gap-2 rounded-md border px-3 py-2 text-xs hover:bg-muted"
    >
      <Database size={15} />
      <span className={query.isError ? 'text-error' : ''}>
        {status}
      </span>
    </Link>
  )
}
