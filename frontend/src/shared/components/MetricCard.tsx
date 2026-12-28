import type { LucideIcon } from 'lucide-react'

interface Props {
  label: string
  value: string | number
  description?: string
  icon: LucideIcon
}

export function MetricCard({
  label, value, description, icon: Icon,
}: Props) {
  return (
    <div className="min-w-0 rounded-lg border bg-card p-5">
      <div className="flex items-center justify-between gap-2">
        <span className="text-sm text-muted-foreground">{label}</span>
        <div className="rounded-md bg-primary/10 p-2 text-primary">
          <Icon size={18} />
        </div>
      </div>
      <p className="mt-3 text-3xl font-semibold tracking-tight tabular-nums">
        {value}
      </p>
      {description && (
        <p className="mt-2 text-xs text-muted-foreground">
          {description}
        </p>
      )}
    </div>
  )
}
