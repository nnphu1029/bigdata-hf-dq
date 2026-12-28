import { Fragment, useState } from 'react'
import { useTranslation } from 'react-i18next'
import {
  ChevronLeft, ChevronRight, ChevronUp, Eye, X, RefreshCw,
} from 'lucide-react'

import {
  useServingFindings,
  useServingFinding,
} from '@/api/hooks/use-dq-serving'

import { formatNumber } from '@/shared/utils/format'

const PAGE_SIZE = 50

const buttonClass =
  'inline-flex items-center justify-center gap-2 rounded-md border ' +
  'px-3 py-2 text-sm hover:bg-muted disabled:opacity-40'

const selectClass =
  'h-9 rounded-md border bg-background px-3 text-sm'

const severityClass: Record<string, string> = {
  ERROR: 'bg-red-500/10 text-red-700 dark:text-red-400',
  WARNING: 'bg-amber-500/10 text-amber-700 dark:text-amber-400',
  REVIEW: 'bg-blue-500/10 text-blue-700 dark:text-blue-400',
  INFO: 'bg-muted text-muted-foreground',
}

function EvidenceViewer({
  runId,
  issueId,
  onClose,
}: {
  runId: string
  issueId: string
  onClose: () => void
}) {
  const { t } = useTranslation()
  const query = useServingFinding(runId, issueId)

  return (
    <section className="rounded-lg border bg-card p-5">
      <div className="mb-4 flex items-center justify-between">
        <h3 className="font-semibold">
          {t('Finding evidence')}
        </h3>
        <button
          type="button"
          className={buttonClass}
          onClick={onClose}
          aria-label={t('Close')}
        >
          <X className="size-4"/>
        </button>
      </div>

      {query.isPending && (
        <p className="text-sm text-muted-foreground">
          {t('Loading evidence...')}
        </p>
      )}

      {query.isError && (
        <div className="space-y-3">
          <p className="text-sm text-red-600">
            {t('Unable to load finding evidence.')}
          </p>
          <button
            className={buttonClass}
            onClick={() => void query.refetch()}
          >
            {t('Retry')}
          </button>
        </div>
      )}

      {query.data && (
        <div className="space-y-4">
          <dl className="grid gap-3 sm:grid-cols-2">
            {[
              ['Issue ID', query.data.issue_id],
              ['Rule', query.data.rule_id],
              ['Detector', query.data.engine],
              ['Severity', query.data.severity],
              ['OMOP table', query.data.table_name],
              ['Scope', query.data.scope],
              ['Record ID', query.data.record_id],
              ['Patient ID', query.data.person_id],
            ].map(([label, value]) => (
              <div key={label} className="min-w-0">
                <dt className="text-xs text-muted-foreground">
                  {t(String(label))}
                </dt>
                <dd className="break-all text-sm font-medium">
                  {value ?? '—'}
                </dd>
              </div>
            ))}
          </dl>

          <div>
            <h4 className="mb-2 text-sm font-medium">
              {t('Technical evidence')}
            </h4>
            <pre className="max-h-96 overflow-auto rounded-md bg-muted p-4 text-xs">
              {JSON.stringify(query.data.evidence_json, null, 2)}
            </pre>
          </div>
        </div>
      )}
    </section>
  )
}

export function DQFindings({
  runId,
  fixedEngine,
}: {
  runId: string
  fixedEngine?: string
}) {
  const { t } = useTranslation()

  const [engine, setEngine] = useState('')
  const [severity, setSeverity] = useState('')
  const [table, setTable] = useState('')
  const [scope, setScope] = useState('')
  const [page, setPage] = useState(0)
  const [selected, setSelected] = useState('')

  const query = useServingFindings(runId, {
    limit: PAGE_SIZE,
    offset: page * PAGE_SIZE,
    engine: fixedEngine || engine || undefined,
    severity: severity || undefined,
    table_name: table || undefined,
    scope: scope || undefined,
  })

  const total = query.data?.total ?? 0
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE))

  function changeFilter(
    setter: (value: string) => void,
    value: string,
  ) {
    setter(value)
    setPage(0)
    setSelected('')
  }

  return (
    <div className="space-y-4">
      <section className="rounded-lg border bg-card">
        <div className="flex flex-wrap items-center gap-3 border-b p-4">
          {!fixedEngine && (
            <select
              className={selectClass}
              aria-label={t('Detector')}
              value={engine}
              onChange={e => changeFilter(setEngine, e.target.value)}
            >
              <option value="">{t('All detectors')}</option>
              {['SPARK_SQL', 'IQR', 'PSI', 'ISOLATION_FOREST'].map(v => (
                <option key={v} value={v}>{v}</option>
              ))}
            </select>
          )}

          <select
            className={selectClass}
            aria-label={t('Severity')}
            value={severity}
            onChange={e => changeFilter(setSeverity, e.target.value)}
          >
            <option value="">{t('All severities')}</option>
            {['ERROR', 'WARNING', 'REVIEW', 'INFO'].map(v => (
              <option key={v} value={v}>{t(v)}</option>
            ))}
          </select>

          <select
            className={selectClass}
            aria-label={t('OMOP table')}
            value={table}
            onChange={e => changeFilter(setTable, e.target.value)}
          >
            <option value="">{t('All tables')}</option>
            {[
              'PERSON', 'CONDITION_OCCURRENCE',
              'MEASUREMENT', 'DRUG_EXPOSURE',
            ].map(v => (
              <option key={v} value={v}>{v}</option>
            ))}
          </select>

          <select
            className={selectClass}
            aria-label={t('Scope')}
            value={scope}
            onChange={e => changeFilter(setScope, e.target.value)}
          >
            <option value="">{t('All scopes')}</option>
            {['RECORD', 'PATIENT_YEAR', 'POPULATION'].map(v => (
              <option key={v} value={v}>{t(v)}</option>
            ))}
          </select>

          <button
            className={buttonClass}
            onClick={() => {
              setEngine('')
              setSeverity('')
              setTable('')
              setScope('')
              setPage(0)
              setSelected('')
            }}
          >
            {t('Clear filters')}
          </button>

          <button
            className={`${buttonClass} ml-auto`}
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
            {t('Loading findings...')}
          </p>
        )}

        {query.isError && (
          <p className="p-6 text-sm text-red-600">
            {t('Unable to load findings. Refresh to retry.')}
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
                      'OMOP table', 'Scope', 'Record ID',
                      'Evidence',
                    ].map(label => (
                      <th key={label} className="whitespace-nowrap p-3">
                        {t(label)}
                      </th>
                    ))}
                  </tr>
                </thead>

                <tbody>
                  {query.data.items.map(item => (
                    <Fragment key={item.issue_id}>
                    <tr
                      className={`border-t hover:bg-muted/30 ${
                        selected === item.issue_id ? 'bg-muted/50' : ''
                      }`}
                    >
                      <td className="p-3">
                        <span className={`rounded px-2 py-1 text-xs font-medium ${
                          severityClass[item.severity] ?? 'bg-muted'
                        }`}>
                          {t(item.severity)}
                        </span>
                      </td>
                      <td className="p-3 text-xs">{item.engine}</td>
                      <td className="max-w-64 break-all p-3 font-mono text-xs">
                        {item.rule_id}
                      </td>
                      <td className="p-3 text-xs">{item.table_name}</td>
                      <td className="p-3 text-xs">{t(item.scope)}</td>
                      <td className="max-w-40 truncate p-3 font-mono text-xs">
                        {item.record_id ?? '—'}
                      </td>
                      <td className="p-3">
                        <button
                          className={buttonClass}
                          aria-expanded={selected === item.issue_id}
                          onClick={() => setSelected(
                            current => current === item.issue_id
                              ? '' : item.issue_id
                          )}
                          aria-label={`${t('View evidence')} ${item.issue_id}`}
                        >
                          {selected === item.issue_id
                            ? <ChevronUp className="size-4"/>
                            : <Eye className="size-4"/>
                          }
                        </button>
                      </td>
                    </tr>

                    {selected === item.issue_id && (
                      <tr className="border-t bg-muted/20">
                        <td colSpan={7} className="p-4">
                          <EvidenceViewer
                            key={`${runId}:${item.issue_id}`}
                            runId={runId}
                            issueId={item.issue_id}
                            onClose={() => setSelected('')}
                          />
                        </td>
                      </tr>
                    )}
                    </Fragment>
                  ))}
                </tbody>
              </table>
            </div>

            {!total && (
              <p className="p-8 text-center text-sm text-muted-foreground">
                {t('No matching findings.')}
              </p>
            )}

            <div className="flex flex-wrap items-center justify-between gap-3 border-t p-4">
              <span className="text-sm text-muted-foreground">
                {formatNumber(total)} {t('findings')}
              </span>

              <div className="flex items-center gap-3">
                <button
                  className={buttonClass}
                  disabled={page === 0}
                  onClick={() => {
                    setPage(p => p - 1)
                    setSelected('')
                  }}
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
                  onClick={() => {
                    setPage(p => p + 1)
                    setSelected('')
                  }}
                  aria-label={t('Next page')}
                >
                  <ChevronRight className="size-4"/>
                </button>
              </div>
            </div>
          </>
        )}
      </section>


    </div>
  )
}
