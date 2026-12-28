import { useTranslation } from 'react-i18next'
import { useServingTableMetrics } from '@/api/hooks/use-dq-serving'
import { formatNumber } from '@/shared/utils/format'

export function DQTableMetrics({ runId }: { runId: string }) {
  const { t, i18n } = useTranslation()
  const query = useServingTableMetrics(runId)

  const percent = (value: number) =>
    new Intl.NumberFormat(
      i18n.resolvedLanguage === 'vi' ? 'vi-VN' : 'en-US',
      { maximumFractionDigits: 2 },
    ).format(value) + '%'

  if (query.isPending) {
    return (
      <p className="rounded-lg border bg-card p-6 text-sm text-muted-foreground">
        {t('Loading table metrics...')}
      </p>
    )
  }

  if (query.isError) {
    return (
      <section className="space-y-3 rounded-lg border bg-card p-5">
        <p className="text-sm text-red-600">
          {t('Unable to load table metrics.')}
        </p>
        <button
          className="rounded-md border px-3 py-2 text-sm hover:bg-muted"
          onClick={() => void query.refetch()}
        >
          {t('Retry')}
        </button>
      </section>
    )
  }

  const items = query.data.items

  return (
    <div className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {items.map(item => (
          <section
            key={item.table_name}
            className="min-w-0 rounded-lg border bg-card p-5"
          >
            <h3 className="break-all text-xs font-semibold">
              {item.table_name}
            </h3>

            <p className="mt-3 text-3xl font-semibold tabular-nums">
              {formatNumber(item.total_records)}
            </p>
            <p className="text-xs text-muted-foreground">
              {t('Total records')}
            </p>

            <div className="my-4 flex h-3 overflow-hidden rounded-full bg-muted">
              <div
                className="bg-emerald-600"
                style={{
                  width: `${item.total_records
                    ? item.clean_records / item.total_records * 100
                    : 0}%`,
                }}
              />
              <div
                className="bg-amber-500"
                style={{ width: `${item.affected_rate_pct}%` }}
              />
            </div>

            <div className="space-y-2 text-sm">
              <div className="flex justify-between gap-2">
                <span>{t('Clean records')}</span>
                <span className="font-medium text-emerald-700 dark:text-emerald-400">
                  {formatNumber(item.clean_records)}
                </span>
              </div>
              <div className="flex justify-between gap-2">
                <span>{t('Affected records')}</span>
                <span className="font-medium text-amber-700 dark:text-amber-400">
                  {formatNumber(item.affected_records)}
                </span>
              </div>
              <div className="flex justify-between gap-2 border-t pt-2">
                <span>{t('Affected rate')}</span>
                <span className="font-semibold tabular-nums">
                  {percent(item.affected_rate_pct)}
                </span>
              </div>
            </div>
          </section>
        ))}
      </div>

      <section className="rounded-lg border bg-card p-5">
        <h2 className="font-semibold">
          {t('Quality by OMOP table')}
        </h2>

        <div className="mt-5 space-y-5">
          {[...items]
            .sort((a, b) => b.affected_rate_pct - a.affected_rate_pct)
            .map(item => (
              <div key={item.table_name}>
                <div className="mb-2 flex justify-between gap-3 text-sm">
                  <span className="break-all">{item.table_name}</span>
                  <span className="font-medium tabular-nums">
                    {percent(item.affected_rate_pct)}
                  </span>
                </div>

                <div className="h-3 overflow-hidden rounded-full bg-muted">
                  <div
                    className="h-full rounded-full bg-amber-500"
                    style={{ width: `${item.affected_rate_pct}%` }}
                  />
                </div>
              </div>
            ))}
        </div>

        {!items.length && (
          <p className="mt-4 text-sm text-muted-foreground">
            {t('No table metrics available.')}
          </p>
        )}

        <p className="mt-5 text-xs text-muted-foreground">
          {t('Record-level quality is distinct from patient-level DQ Score.')}
        </p>
      </section>
    </div>
  )
}
