import { useTranslation } from 'react-i18next'
import { AlertCircle, Inbox, RefreshCw } from 'lucide-react'

interface Props {
  state: 'loading' | 'error' | 'empty'
  message?: string
  onRetry?: () => void
}

export function QueryState({ state, message, onRetry }: Props) {
  const { t } = useTranslation()
  if (state === 'loading') {
    return (
      <div role="status" aria-label={t('Loading')} className="space-y-3 rounded-lg border bg-card p-5">
        {Array.from({ length: 4 }, (_, i) => (
          <div key={i} className="h-10 animate-pulse rounded-md bg-muted" />
        ))}
      </div>
    )
  }

  const Icon = state === 'error' ? AlertCircle : Inbox

  return (
    <div className="flex min-h-48 flex-col items-center justify-center gap-3 rounded-lg border bg-card p-6 text-center">
      <Icon size={28} className="text-muted-foreground" />
      <p className="font-medium">
        {state === 'error' ? t('Unable to load data') : t('No data available')}
      </p>
      {message && (
        <p className="text-sm text-muted-foreground">{t(message)}</p>
      )}
      {onRetry && (
        <button
          onClick={onRetry}
          className="flex items-center gap-2 rounded-md border px-3 py-2 text-sm hover:bg-muted"
        >
          <RefreshCw size={14} />
          {t('Retry')}
        </button>
      )}
    </div>
  )
}
