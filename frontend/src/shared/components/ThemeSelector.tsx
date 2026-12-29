import { Moon, Sun, Monitor } from 'lucide-react'
import { useTheme } from 'next-themes'
import { useTranslation } from 'react-i18next'

export function ThemeSelector() {
  const { t } = useTranslation()
  const { theme, setTheme } = useTheme()

  const current = theme ?? 'light'

  const Icon =
    current === 'dark'
      ? Moon
      : current === 'system'
        ? Monitor
        : Sun

  return (
    <div className="flex shrink-0 items-center gap-2 rounded-md border bg-card px-2 py-1.5">
      <Icon
        size={15}
        className="text-muted-foreground"
        aria-hidden="true"
      />

      <select
        aria-label={t('Color theme')}
        title={t('Color theme')}
        value={current}
        onChange={event => setTheme(event.target.value)}
        className="cursor-pointer bg-transparent text-xs font-medium"
      >
        <option value="light">{t('Light theme')}</option>
        <option value="dark">{t('Dark theme')}</option>
        <option value="system">{t('System theme')}</option>
      </select>
    </div>
  )
}
