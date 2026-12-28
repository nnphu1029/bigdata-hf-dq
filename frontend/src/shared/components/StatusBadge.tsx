import { useTranslation } from 'react-i18next'

interface Props {
  status: string
}

export function StatusBadge({ status }: Props) {
  const { t } = useTranslation()
  const ready = status === 'ready'

  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium ${
      ready
        ? 'bg-success/10 text-success'
        : 'bg-muted text-muted-foreground'
    }`}>
      <span className="size-1.5 rounded-full bg-current" />
      {ready ? t('Landing ready') : t(status)}
    </span>
  )
}
