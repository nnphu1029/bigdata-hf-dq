import { useTranslation } from 'react-i18next'
import { Server, Cpu, HardDrive } from 'lucide-react'
import type {
  HostResource,
  SparkResource,
} from '../../../api/services/monitoring'

function formatGiB(bytes?: number) {
  return bytes == null
    ? '—'
    : `${(bytes / 1024 ** 3).toFixed(1)} GiB`
}

export function UsageBar({
  label,
  percent,
  detail,
}: {
  label: string
  percent?: number
  detail?: string
}) {
  const valid = percent != null && Number.isFinite(percent)
  const value = valid ? Math.max(0, Math.min(100, percent)) : 0

  const color = value >= 90
    ? 'bg-destructive'
    : value >= 75
      ? 'bg-warning'
      : 'bg-primary'

  return (
    <div className="space-y-1.5">
      <div className="flex justify-between gap-2 text-sm">
        <span className="text-muted-foreground">{label}</span>
        <span className="font-medium tabular-nums">
          {valid ? `${value.toFixed(1)}%` : '—'}
        </span>
      </div>
      <div
        className="h-2 overflow-hidden rounded-full bg-muted"
        role={valid ? 'progressbar' : undefined}
        aria-label={label}
        aria-valuenow={valid ? value : undefined}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        {valid && (
          <div
            className={`h-full rounded-full ${color}`}
            style={{ width: `${value}%` }}
          />
        )}
      </div>
      {detail && (
        <p className="text-xs text-muted-foreground">{detail}</p>
      )}
    </div>
  )
}

export function HostCard({
  name,
  host,
}: {
  name: string
  host: HostResource
}) {
  const { t } = useTranslation()
  const available = host.status !== 'unavailable'
    && host.cpu_percent != null

  const usedMemory = host.memory_total_bytes != null
    && host.memory_available_bytes != null
    ? host.memory_total_bytes - host.memory_available_bytes
    : undefined

  return (
    <article className="min-w-0 space-y-5 rounded-lg border bg-card p-5">
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-3">
          <Server size={20} className="text-primary" />
          <div>
            <h3 className="font-semibold">{name}</h3>
            <p className="text-xs text-muted-foreground">
              {host.hostname || '—'}
            </p>
          </div>
        </div>
        <span className={`text-xs font-medium ${
          available ? 'text-success' : 'text-destructive'
        }`}>
          {t(available ? 'Online' : 'Unavailable')}
        </span>
      </div>

      {available ? (
        <>
          <UsageBar
            label={t('CPU utilization')}
            percent={host.cpu_percent}
            detail={`${host.cpu_cores ?? '—'} ${t('logical cores')}`}
          />
          <UsageBar
            label={t('Memory utilization')}
            percent={host.memory_percent}
            detail={`${formatGiB(usedMemory)} / ${formatGiB(host.memory_total_bytes)}`}
          />
          <div className="space-y-4 border-t pt-4">
            <div className="flex items-center gap-2 text-sm font-medium">
              <HardDrive size={16} />
              {t('Storage')}
            </div>
            {(host.disks ?? []).map(disk => (
              <UsageBar
                key={disk.path}
                label={disk.path}
                percent={disk.usage_percent}
                detail={`${formatGiB(disk.used_bytes)} / ${formatGiB(disk.total_bytes)}`}
              />
            ))}
          </div>
        </>
      ) : (
        <p className="text-sm text-muted-foreground">
          {t('Resource metrics unavailable')}
        </p>
      )}
    </article>
  )
}

function ratio(used?: number, total?: number) {
  return used != null && total != null && total > 0
    ? used / total * 100
    : undefined
}

export function SparkCard({ spark }: { spark: SparkResource }) {
  const { t } = useTranslation()
  const online = spark.status.toUpperCase() === 'ALIVE'

  return (
    <article className="space-y-5 rounded-lg border bg-card p-5">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Cpu size={20} className="text-primary" />
          <h3 className="font-semibold">Spark Cluster</h3>
        </div>
        <span className={`text-xs font-medium ${
          online ? 'text-success' : 'text-destructive'
        }`}>
          {t(online ? 'Online' : 'Unavailable')}
        </span>
      </div>

      {online ? (
        <>
          <div className="grid gap-5 md:grid-cols-2">
            <UsageBar
              label={t('Allocated Spark cores')}
              percent={ratio(spark.cores_used, spark.cores_total)}
              detail={`${spark.cores_used ?? '—'} / ${spark.cores_total ?? '—'} ${t('cores')}`}
            />
            <UsageBar
              label={t('Allocated Spark memory')}
              percent={ratio(
                spark.memory_used_mib,
                spark.memory_total_mib,
              )}
              detail={`${spark.memory_used_mib ?? '—'} / ${spark.memory_total_mib ?? '—'} MiB`}
            />
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b text-xs text-muted-foreground">
                <tr>
                  <th className="py-2">{t('Worker')}</th>
                  <th>{t('Status')}</th>
                  <th>{t('Cores allocated')}</th>
                  <th>{t('Memory allocated')}</th>
                </tr>
              </thead>
              <tbody>
                {(spark.workers ?? []).map((worker, index) => (
                  <tr
                    key={`${worker.host}-${index}`}
                    className="border-b last:border-0"
                  >
                    <td className="py-3 font-medium">
                      {worker.host === '192.168.1.186'
                        ? 'Compute CI'
                        : worker.host === '192.168.1.60'
                          ? 'ASUS'
                          : worker.host}
                      <div className="text-xs text-muted-foreground">
                        {worker.host}
                      </div>
                    </td>
                    <td className={
                      worker.state === 'ALIVE'
                        ? 'text-success'
                        : 'text-destructive'
                    }>
                      {worker.state}
                    </td>
                    <td className="tabular-nums">
                      {worker.cores_used} / {worker.cores_total}
                    </td>
                    <td className="tabular-nums">
                      {worker.memory_used_mib} / {worker.memory_total_mib} MiB
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      ) : (
        <p className="text-sm text-muted-foreground">
          {t('Spark metrics unavailable')}
        </p>
      )}
    </article>
  )
}
