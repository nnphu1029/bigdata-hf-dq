import { useTranslation } from 'react-i18next'
import {
  Layers, Database, HardDrive, Files,
  RefreshCw, ArrowRight, Activity,
  Upload, ShieldCheck, GitMerge,
} from 'lucide-react'
import { Link } from 'react-router-dom'
import { useBatches } from '../../api/hooks/use-batches'
import { useHealth } from '../../api/hooks/use-health'
import { useActiveBatch } from '../../shared/hooks/use-active-batch'
import { PageHeader } from '../../shared/components/PageHeader'
import { MetricCard } from '../../shared/components/MetricCard'
import { QueryState } from '../../shared/components/QueryState'
import { StatusBadge } from '../../shared/components/StatusBadge'
import {
  formatNumber, formatBytes, formatDate,
} from '../../shared/utils/format'

const quickActions = [
  { label: 'Ingest data', path: '/ingestion', icon: Upload },
  { label: 'Harmonization', path: '/harmonization', icon: GitMerge },
  { label: 'Data quality', path: '/quality', icon: ShieldCheck },
  { label: 'System monitor', path: '/system', icon: Activity },
]

export default function Page() {
  const { t } = useTranslation()
  const batches = useBatches()
  const health = useHealth()
  const { batchPath } = useActiveBatch()

  const rows = batches.data?.batches ?? []

  const totals = rows.reduce(
    (acc, batch) => ({
      records: acc.records + (batch.total_records ?? 0),
      files: acc.files + batch.file_count,
      bytes: acc.bytes + batch.size_bytes,
    }),
    { records: 0, files: 0, bytes: 0 },
  )

  const knownRecordBatches = rows.filter(
    batch => batch.total_records !== null,
  ).length

  const sources = new Map<string, number>()

  for (const batch of rows) {
    sources.set(batch.source, (sources.get(batch.source) ?? 0) + 1)
  }

  const sourceRows = [...sources.entries()]
    .sort((a, b) => b[1] - a[1])

  return (
    <section className="space-y-6">
      <PageHeader
        title={t("Overview")}
        description={t("Monitor registry ingestion and data processing.")}
        actions={
          <button
            onClick={() => {
              void batches.refetch()
              void health.refetch()
            }}
            disabled={batches.isFetching || health.isFetching}
            className="flex items-center gap-2 rounded-md border bg-card px-3 py-2 text-sm hover:bg-muted disabled:opacity-50"
          >
            <RefreshCw
              size={15}
              className={batches.isFetching ? 'animate-spin' : ''}
            />
            {t("Refresh")}
          </button>
        }
      />

      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border bg-card px-5 py-4">
        <div className="flex items-center gap-3">
          <div className="rounded-lg bg-primary/10 p-2.5 text-primary">
            <Activity size={22} />
          </div>
          <div>
            <p className="font-medium">{t("Backend connectivity")}</p>
            <p className="text-xs text-muted-foreground">
              {t("FastAPI connectivity check")}
            </p>
          </div>
        </div>
        <span className={`flex items-center gap-2 text-sm font-medium ${
          health.isError
            ? 'text-error'
            : health.isSuccess
              ? 'text-success'
              : 'text-muted-foreground'
        }`}>
          <span className="size-2 rounded-full bg-current" />
          {health.isError
            ? t('Unavailable')
            : health.isSuccess
              ? t('Connected')
              : t('Checking')}
        </span>
      </div>

      {batches.isPending ? (
        <QueryState state="loading" />
      ) : batches.isError && !batches.data ? (
        <QueryState
          state="error"
          message={t("Unable to retrieve landing batch metadata.")}
          onRetry={() => void batches.refetch()}
        />
      ) : (
        <>
          {batches.isError && (
            <div role="alert" className="rounded-lg border p-3 text-sm text-warning">
              {t("Refresh failed. Showing previously loaded data.")}
            </div>
          )}

          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard
              label={t("Landing batches")}
              value={formatNumber(batches.data?.total ?? 0)}
              description={t("Available source batches")}
              icon={Layers}
            />
            <MetricCard
              label={t("Source records")}
              value={knownRecordBatches > 0
                ? formatNumber(totals.records)
                : t('Unknown')}
              description={t(
                'Known records · {{known}}/{{total}} batches reported',
                {
                  known: formatNumber(knownRecordBatches),
                  total: formatNumber(rows.length),
                },
              )}
              icon={Database}
            />
            <MetricCard
              label={t("Source files")}
              value={formatNumber(totals.files)}
              description={t("Files registered in Landing")}
              icon={Files}
            />
            <MetricCard
              label={t("Source data size")}
              value={formatBytes(totals.bytes)}
              description={t("Landing file sizes")}
              icon={HardDrive}
            />
          </div>

          <div className="grid gap-4 xl:grid-cols-3">
            <div className="rounded-lg border bg-card p-5 xl:col-span-2">
              <h2 className="text-lg font-semibold">{t("Batch distribution")}</h2>
              <p className="mt-1 text-xs text-muted-foreground">
                {t("Number of landing batches by source")}
              </p>

              <div className="mt-6 space-y-5">
                {sourceRows.length === 0 && (
                  <p className="text-sm text-muted-foreground">
                    {t("No source batches available.")}
                  </p>
                )}

                {sourceRows.map(([source, count]) => (
                  <div key={source}>
                    <div className="mb-2 flex justify-between gap-2 text-sm">
                      <span className="truncate">{source}</span>
                      <span className="tabular-nums">
                        {formatNumber(count)}
                      </span>
                    </div>
                    <div className="h-2.5 overflow-hidden rounded-full bg-muted">
                      <div
                        className="h-full rounded-full bg-primary"
                        style={{
                          width: `${count / rows.length * 100}%`,
                        }}
                      />
                    </div>
                  </div>
                ))}
              </div>
            </div>

            <div className="rounded-lg border bg-card p-5">
              <h2 className="text-lg font-semibold">{t("Quick actions")}</h2>
              <div className="mt-4 space-y-2">
                {quickActions.map(({ label, path, icon: Icon }) => (
                  <Link
                    key={path}
                    to={batchPath(path)}
                    className="flex items-center gap-3 rounded-md border px-3 py-3 text-sm hover:bg-muted"
                  >
                    <Icon size={17} className="text-primary" />
                    <span className="flex-1">{t(String(label))}</span>
                    <ArrowRight size={14} className="text-muted-foreground" />
                  </Link>
                ))}
              </div>
            </div>
          </div>

          <div className="overflow-hidden rounded-lg border bg-card">
            <div className="flex items-center justify-between gap-3 p-5">
              <div>
                <h2 className="text-lg font-semibold">{t("Recent batches")}</h2>
                <p className="mt-1 text-xs text-muted-foreground">
                  {t("Latest available landing datasets")}
                </p>
              </div>
              <Link
                to={batchPath('/batches')}
                className="flex items-center gap-2 text-sm font-medium text-primary"
              >
                {t("View all")} <ArrowRight size={15} />
              </Link>
            </div>

            {rows.length === 0 ? (
              <QueryState state="empty" />
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full whitespace-nowrap text-left text-sm">
                  <thead className="border-y bg-muted/40 text-xs text-muted-foreground">
                    <tr>
                      {['Batch ID', 'Source', 'Records', 'Created', 'Status'].map(label => (
                        <th key={t(String(label))} className="px-5 py-3 font-medium">
                          {t(String(label))}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {rows.slice(0, 5).map(batch => (
                      <tr
                        key={`${batch.source}:${batch.batch_id}`}
                        className="border-b last:border-0 hover:bg-muted/30"
                      >
                        <td className="px-5 py-3 font-mono text-xs">
                          <Link
                            className="text-primary hover:underline"
                            title={batch.batch_id}
                            to={`/batches?${new URLSearchParams({
                              source: batch.source,
                              batch: batch.batch_id,
                            })}`}
                          >
                            {batch.batch_id.slice(0, 12)}
                          </Link>
                        </td>
                        <td className="px-5 py-3">{batch.source}</td>
                        <td className="px-5 py-3 tabular-nums">
                          {formatNumber(batch.total_records)}
                        </td>
                        <td className="px-5 py-3 text-muted-foreground">
                          {formatDate(batch.created_at)}
                        </td>
                        <td className="px-5 py-3">
                          <StatusBadge status={batch.status} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      )}

      <div className="rounded-lg border border-dashed bg-card p-5">
        <h2 className="font-semibold">{t("Registry quality & publication")}</h2>
        <p className="mt-2 text-sm text-muted-foreground">
          {t("Quality scores, correction metrics and Gold eligibility will be available after pipeline summary integration.")}
        </p>
      </div>
    </section>
  )
}
