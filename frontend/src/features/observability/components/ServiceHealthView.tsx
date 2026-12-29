import { useTranslation } from 'react-i18next'
import { useSystemHealth } from '../../../api/services/monitoring'
import { QueryState } from '../../../shared/components/QueryState'

const serviceNames: Record<string, string> = {
  fastapi: 'FastAPI',
  postgresql: 'PostgreSQL',
  minio: 'Silo (S3)',
  airflow: 'Airflow',
  spark_master: 'Spark Master',
  spark_worker_1: 'Spark Worker 1',
  spark_worker_2: 'Spark Worker 2',
  asus_monitor: 'ASUS Monitoring Agent',
}

export function ServiceHealthView() {
  const { t } = useTranslation()
  const health = useSystemHealth()

  return (
    <div className="space-y-2">
      {health.isError && health.data && (
        <p role="alert" className="text-xs text-warning">
          {t('Some monitoring data could not be refreshed. Previously collected data may be stale.')}
        </p>
      )}

<section className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold">
            {t('Service Health')}
          </h2>
          {health.data && (
            <span className="text-xs text-muted-foreground">
              {t('Last collected')}: {
                new Date(health.data.collected_at).toLocaleString()
              }
            </span>
          )}
        </div>

        {health.data ? (
          <div className="overflow-x-auto rounded-lg border bg-card">
            <table className="w-full text-left text-xs">
              <thead className="border-b bg-muted/40 text-xs text-muted-foreground">
                <tr>
                  <th className="px-3 py-2">{t('Service')}</th>
                  <th className="px-3 py-2">{t('Status')}</th>
                  <th className="px-3 py-2">{t('Latency')}</th>
                </tr>
              </thead>
              <tbody>
                {health.data.services.map(service => (
                  <tr
                    key={service.name}
                    className="border-b last:border-0"
                  >
                    <td className="px-3 py-2 font-medium">
                      {serviceNames[service.name] ?? service.name}
                    </td>
                    <td className="px-3 py-2">
                      <span className={`inline-flex items-center gap-2 ${
                        service.status === 'healthy'
                          ? 'text-success'
                          : service.status === 'degraded'
                            ? 'text-warning'
                            : 'text-destructive'
                      }`}>
                        <span className="size-2 rounded-full bg-current" />
                        {t(service.status)}
                      </span>
                    </td>
                    <td className="px-3 py-2 tabular-nums">
                      {service.latency_ms == null
                        ? '—'
                        : `${service.latency_ms.toFixed(1)} ms`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <QueryState
            state={health.isError ? 'error' : 'loading'}
            onRetry={() => void health.refetch()}
          />
        )}
      </section>
    </div>
  )
}
