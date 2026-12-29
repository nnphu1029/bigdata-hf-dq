import { FileText } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useWorkspaceStore } from '../../stores/workspace'

interface Props {
  dagId: string
  runId: string
  taskId?: string
  label?: string
}

export function ViewLogsButton({
  dagId, runId, taskId, label,
}: Props) {
  const { t } = useTranslation()
  const openLogs = useWorkspaceStore(s => s.openLogs)

  return (
    <button
      type="button"
      disabled={!dagId || !runId}
      title={t('View logs')}
      aria-label={`${t('View logs')}: ${label ?? taskId ?? runId}`}
      onClick={() => openLogs(dagId, runId, taskId)}
      className="inline-flex items-center gap-1.5 text-left text-xs font-medium text-primary hover:underline disabled:opacity-50"
    >
      <FileText size={14} aria-hidden="true" />
      {label ?? t('View logs')}
    </button>
  )
}
