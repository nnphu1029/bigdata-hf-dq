import { CircleUserRound } from 'lucide-react'
import { ActiveBatchStatus } from '../shared/components/ActiveBatchStatus'
import { useHealth } from '../api/hooks/use-health'
import { getRuntimeConfig } from '../app/runtime-config'

interface Props {
  title: string
}

export function Header({ title }: Props) {
  const health = useHealth()
  const { environment } = getRuntimeConfig()

  return (
    <header className="flex h-16 shrink-0 items-center justify-between gap-4 border-b bg-card px-6">
      <div className="flex items-center gap-3">
        <span className="text-xs text-muted-foreground">
          Workspace
        </span>
        <span className="text-muted-foreground">/</span>
        <span className="font-medium">{title}</span>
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
            ? 'API unavailable'
            : health.isSuccess
              ? 'API connected'
              : 'Connecting'}
        </span>

        <span className="rounded-md bg-muted px-2 py-1 text-xs capitalize text-muted-foreground">
          {environment}
        </span>

        <CircleUserRound
          size={22}
          className="text-muted-foreground"
          aria-label="Account not connected"
        />
      </div>
    </header>
  )
}
