import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ChevronLeft, ChevronRight, RefreshCw } from 'lucide-react'
import { useServingGroups } from '@/api/hooks/use-dq-serving'
import { formatNumber } from '@/shared/utils/format'

const PAGE_SIZE = 50

const buttonClass =
  'inline-flex items-center justify-center gap-2 rounded-md border ' +
  'px-3 py-2 text-sm hover:bg-muted disabled:opacity-40'

export function DQGroups({ runId }: { runId: string }) {
  const { t } = useTranslation()
  const [page, setPage] = useState(0)

  const query = useServingGroups(
    runId, PAGE_SIZE, page * PAGE_SIZE,
  )

  const total = query.data?.total ?? 0
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE))

  return (
    <section className="rounded-lg border bg-card">
      <div className="flex items-center justify-between gap-3 border-b p-5">
        <div>
          <h2 className="font-semibold">{t('Issue groups')}</h2>
          <p className="mt-1 text-sm text-muted-foreground">
            {t('Findings consolidated by error characteristics.')}
          </p>
        </div>

        <button
          className={buttonClass}
          disabled={query.isFetching}
          onClick={() => void query.refetch()}
          aria-label={t('Refresh')}
        >
          <RefreshCw className={`size-4 ${
            query.isFetching ? 'animate-spin' : ''
          }`}/>
        </button>
      </div>

      {query.isPending && (
        <p className="p-6 text-sm text-muted-foreground">
          {t('Loading issue groups...')}
        </p>
      )}

      {query.isError && (
        <p className="p-6 text-sm text-red-600">
          {t('Unable to load issue groups.')}
        </p>
      )}

      {query.isSuccess && (
        <>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="bg-muted/60 text-xs text-muted-foreground">
                <tr>
                  {[
                    'Severity', 'Detector', 'Rule',
                    'Issue type', 'OMOP table',
                    'Findings', 'Affected patients',
                  ].map(label => (
                    <th key={label} className="whitespace-nowrap p-3">
                      {t(label)}
                    </th>
                  ))}
                </tr>
              </thead>

              <tbody>
                {query.data.items.map(item => (
                  <tr
                    key={item.group_id}
                    className="border-t hover:bg-muted/30"
                  >
                    <td className="p-3">{t(item.severity)}</td>
                    <td className="p-3 text-xs">{item.engine}</td>
                    <td className="max-w-64 break-all p-3 font-mono text-xs">
                      {item.rule_id}
                    </td>
                    <td className="p-3 text-xs">{item.issue_type}</td>
                    <td className="p-3 text-xs">{item.table_name}</td>
                    <td className="p-3 font-semibold tabular-nums">
                      {formatNumber(item.issue_count)}
                    </td>
                    <td className="p-3 tabular-nums">
                      {formatNumber(item.person_count)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {!total && (
            <p className="p-8 text-center text-sm text-muted-foreground">
              {t('No issue groups.')}
            </p>
          )}

          <div className="flex items-center justify-between gap-3 border-t p-4">
            <span className="text-sm text-muted-foreground">
              {formatNumber(total)} {t('groups')}
            </span>

            <div className="flex items-center gap-3">
              <button
                className={buttonClass}
                disabled={page === 0}
                onClick={() => setPage(p => p - 1)}
                aria-label={t('Previous page')}
              >
                <ChevronLeft className="size-4"/>
              </button>

              <span className="text-sm tabular-nums">
                {page + 1} / {pages}
              </span>

              <button
                className={buttonClass}
                disabled={page + 1 >= pages}
                onClick={() => setPage(p => p + 1)}
                aria-label={t('Next page')}
              >
                <ChevronRight className="size-4"/>
              </button>
            </div>
          </div>
        </>
      )}
    </section>
  )
}
