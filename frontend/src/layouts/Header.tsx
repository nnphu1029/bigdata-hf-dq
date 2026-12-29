import { useTranslation } from 'react-i18next'
import { Languages, CircleUserRound } from 'lucide-react'
import { ThemeSelector } from '../shared/components/ThemeSelector'
import { ActiveBatchStatus } from '../shared/components/ActiveBatchStatus'
import { useHealth } from '../api/hooks/use-health'
import { getRuntimeConfig } from '../app/runtime-config'

interface Props {
  title: string
}

export function Header({ title }: Props) {
  const { t, i18n } = useTranslation()
  const health = useHealth()
  const { environment } = getRuntimeConfig()

  return (
    <header className="flex h-16 shrink-0 items-center justify-between gap-4 border-b bg-card px-6">
      <div className="flex items-center gap-3">
        <span className="text-xs text-muted-foreground">
          {t('Workspace')}
        </span>
        <span className="text-muted-foreground">/</span>
        <span className="font-medium">{t(title)}</span>
      </div>

      <div className="flex items-center gap-4">
        <ActiveBatchStatus />

        <span className={`flex items-center gap-1.5 text-xs ${
          health.isError
            ? 'text-error'
            : health.isSuccess
              ? 'text-success'
              : 'text-muted-foreground'
        }`}>
          <span className="size-2 rounded-full bg-current" />
          {health.isError
            ? t('API unavailable')
            : health.isSuccess
              ? t('API connected')
              : t('Connecting')}
        </span>

        <span className="rounded-md bg-muted px-2 py-1 text-xs capitalize text-muted-foreground">
          {t(environment)}
        </span>

        <div className="flex items-center gap-2 rounded-md border px-2 py-1.5">
          <Languages size={15} className="text-muted-foreground" />
          <select
            aria-label={t('Language')}
            value={i18n.resolvedLanguage ?? 'vi'}
            onChange={e => void i18n.changeLanguage(e.target.value)}
            className="bg-transparent text-xs font-medium"
          >
            <option value="vi">VI</option>
            <option value="en">EN</option>
          </select>
        </div>

        <ThemeSelector />

        <CircleUserRound
          size={22}
          className="text-muted-foreground"
          aria-label={t('Account not connected')}
        />
      </div>
    </header>
  )
}
