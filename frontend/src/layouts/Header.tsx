import { useActiveBatch } from '../shared/hooks/use-active-batch'
import { Database, CircleUserRound } from 'lucide-react'
import { Link } from 'react-router-dom'

interface Props {
  title: string
}

export function Header({ title }: Props) {
  const { activeBatch, batchPath } = useActiveBatch()
  return (
    <header className="flex h-16 shrink-0 items-center justify-between gap-4 border-b bg-card px-6">
      <div className="flex items-center gap-3">
        <span className="text-xs text-muted-foreground">Workspace</span>
        <span className="text-muted-foreground">/</span>
        <span className="font-medium">{title}</span>
      </div>

      <div className="flex items-center gap-4">
        <Link
          to={batchPath('/batches')}
          className="flex items-center gap-2 rounded-md border px-3 py-2 text-xs hover:bg-muted"
        >
          <Database size={15} />
          <span title={activeBatch?.batchId}>
            {activeBatch
              ? `${activeBatch.source} / ${activeBatch.batchId.slice(0, 8)}`
              : 'No active batch'}
          </span>
        </Link>

        <span className="rounded-md bg-muted px-2 py-1 text-xs text-muted-foreground">
          Development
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
