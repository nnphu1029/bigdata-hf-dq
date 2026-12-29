import { useTranslation } from 'react-i18next'
import {
  Activity,
  Server,
  Workflow,
  ShieldCheck,
  RefreshCw,
} from 'lucide-react'

import {
  useSystemResources,
  useSystemHealth,
  useSystemActivity,
} from '../../api/services/monitoring'

import { PageHeader } from '../../shared/components/PageHeader'
import { MetricCard } from '../../shared/components/MetricCard'
import { QueryState } from '../../shared/components/QueryState'
import { HostCard, SparkCard } from './components/ResourceCards'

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

export default function Page() {
  const { t } = useTranslation()
  const resources = useSystemResources()
  const health = useSystemHealth()
  const activity = useSystemActivity()

  const refreshing = resources.isFetching
    || health.isFetching
    || activity.isFetching

  const hasError = resources.isError
    || health.isError
    || activity.isError

  const activityAvailable =
    activity.data?.status === 'available'

  function refresh() {
    void Promise.all([
      resources.refetch(),
      health.refetch(),
      activity.refetch(),
    ])
  }

  return (
    <section className="space-y-6">
      <PageHeader
        title={t('System Monitor')}
        description={t('Infrastructure, pipeline jobs and system health.')}
        actions={
          <button
            type="button"
            onClick={refresh}
            disabled={refreshing}
            className="flex items-center gap-2 rounded-md border bg-card px-3 py-2 text-sm hover:bg-muted disabled:opacity-50"
          >
            <RefreshCw
              size={15}
              className={refreshing ? 'animate-spin' : ''}
            />
            {t('Refresh')}
          </button>
        }
      />

      {hasError && (
        <p role="alert" className="rounded-md border p-3 text-sm text-warning">
          {t('Some monitoring data could not be refreshed. Previously collected data may be stale.')}
        </p>
      )}

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard
          label={t('Healthy services')}
          value={health.data
            ? `${health.data.healthy_services}/${health.data.total_services}`
            : '—'}
          description={t('Service health')}
          icon={ShieldCheck}
        />
        <MetricCard
          label={t('Spark workers')}
          value={resources.data?.spark.alive_workers ?? '—'}
          description={t('Online workers')}
          icon={Server}
        />
        <MetricCard
          label={t('Active jobs')}
          value={activityAvailable
            ? activity.data?.active_jobs ?? '—'
            : '—'}
          description={t('Queued and running')}
          icon={Activity}
        />
        <MetricCard
          label={t('Pipeline runs')}
          value={activityAvailable
            ? activity.data?.total_runs ?? '—'
            : '—'}
          description={t('Airflow run history')}
          icon={Workflow}
        />
      </div>

      {activity.data && !activityAvailable && (
        <p className="text-sm text-warning">
          {t('Pipeline history incomplete')}: {
            activity.data.available_dags
          }/{activity.data.total_dags} DAGs
        </p>
      )}

      <section className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-lg font-semibold">
            {t('Infrastructure')}
          </h2>
          {resources.data && (
            <span className="text-xs text-muted-foreground">
              {t('Last collected')}: {
                new Date(resources.data.collected_at).toLocaleString()
              }
            </span>
          )}
        </div>

        {resources.data ? (
          <>
            <div className="grid gap-4 lg:grid-cols-2">
              <HostCard
                name="Compute CI"
                host={resources.data.host}
              />
              <HostCard
                name="ASUS"
                host={resources.data.remote_host}
              />
            </div>
            <SparkCard spark={resources.data.spark} />
          </>
        ) : (
          <QueryState
            state={resources.isError ? 'error' : 'loading'}
            onRetry={() => void resources.refetch()}
          />
        )}
      </section>

      <section className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-lg font-semibold">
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
            <table className="w-full text-left text-sm">
              <thead className="border-b bg-muted/40 text-xs text-muted-foreground">
                <tr>
                  <th className="px-4 py-3">{t('Service')}</th>
                  <th className="px-4 py-3">{t('Status')}</th>
                  <th className="px-4 py-3">{t('Latency')}</th>
                </tr>
              </thead>
              <tbody>
                {health.data.services.map(service => (
                  <tr
                    key={service.name}
                    className="border-b last:border-0"
                  >
                    <td className="px-4 py-3 font-medium">
                      {serviceNames[service.name] ?? service.name}
                    </td>
                    <td className="px-4 py-3">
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
                    <td className="px-4 py-3 tabular-nums">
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
    </section>
  )
}
