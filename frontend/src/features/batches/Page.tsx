import { useTranslation } from 'react-i18next'
import { useMemo, useState } from 'react'
import {
  Plus, Search, RefreshCw, Database,
  ChevronLeft, ChevronRight, X, } from 'lucide-react'
import { Link } from 'react-router-dom'
import { useBatches } from '../../api/hooks/use-batches'
import { useActiveBatch } from '../../shared/hooks/use-active-batch'
import { PageHeader } from '../../shared/components/PageHeader'
import { QueryState } from '../../shared/components/QueryState'
import { StatusBadge } from '../../shared/components/StatusBadge'
import {
  formatNumber, formatBytes, formatDate,
} from '../../shared/utils/format'
import type { Batch } from '../../api/schemas/batch'

const PAGE_SIZE = 50

const inputClass =
  'h-9 rounded-md border bg-background px-3 text-sm'

const buttonClass =
  'inline-flex items-center justify-center gap-2 rounded-md border px-3 py-2 text-sm hover:bg-muted disabled:opacity-40'

export default function Page() {
  const { t } = useTranslation()
  const query = useBatches()
  const {
    activeBatch, selectBatch, clearBatch,
  } = useActiveBatch()

  const [search, setSearch] = useState('')
  const [source, setSource] = useState('')
  const [sort, setSort] = useState('newest')
  const [page, setPage] = useState(0)

  const rows = query.data?.batches

  const sources = useMemo(
    () => [...new Set((rows ?? []).map(b => b.source))].sort(),
    [rows],
  )

  const filtered = useMemo(() => {
    const keyword = search.trim().toLowerCase()

    return (rows ?? [])
      .filter(batch =>
        (!source || batch.source === source) &&
        (!keyword ||
          batch.batch_id.toLowerCase().includes(keyword) ||
          batch.source.toLowerCase().includes(keyword)),
      )
      .sort((a, b) => {
        if (sort === 'records') {
          return (b.total_records ?? -1) - (a.total_records ?? -1)
        }

        if (sort === 'size') {
          return b.size_bytes - a.size_bytes
        }

        return sort === 'oldest'
          ? a.created_at.localeCompare(b.created_at)
          : b.created_at.localeCompare(a.created_at)
      })
  }, [rows, search, source, sort])

  const pageCount = Math.max(
    1, Math.ceil(filtered.length / PAGE_SIZE),
  )

  const currentPage = Math.min(page, pageCount - 1)

  const visible = filtered.slice(
    currentPage * PAGE_SIZE,
    (currentPage + 1) * PAGE_SIZE,
  )

  const selected = rows?.find(batch =>
    batch.source === activeBatch?.source &&
    batch.batch_id === activeBatch?.batchId,
  )

  function choose(batch: Batch) {
    selectBatch({
      source: batch.source,
      batchId: batch.batch_id,
    })
  }

  return (
    <section className="space-y-6">
      <PageHeader
        title={t("Data Batches")}
        description={t("Manage source datasets and select a processing workspace.")}
        actions={
          <>
            <button
              type="button"
              className={`${buttonClass} !border-red-500/40 !text-red-500 hover:!bg-red-500/10`}
              onClick={() => void resetAllBatches()}
            >
              {t("Reset all")}
            </button>

            <button
              className={buttonClass}
              disabled={query.isFetching}
              onClick={() => void query.refetch()}
            >
              <RefreshCw
                size={15}
                className={query.isFetching ? 'animate-spin' : ''}
              />


              {t("Refresh")}
            </button>

            <Link
              to="/ingestion"
              className="flex items-center gap-2 rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground"
            >
              <Plus size={16} />
              {t("New batch")}
            </Link>
          </>
        }
      />

      {query.isPending ? (
        <QueryState state="loading" />
      ) : query.isError && !query.data ? (
        <QueryState
          state="error"
          onRetry={() => void query.refetch()}
        />
      ) : (
        <>
          {query.isError && (
            <div role="alert" className="rounded-lg border p-3 text-sm text-warning">
              {t("Refresh failed. Showing previously loaded data.")}
            </div>
          )}

          <div className="grid gap-4 sm:grid-cols-3">
            {[
              ['Available batches', query.data?.total ?? 0],
              ['Data sources', sources.length],
              ['Matching batches', filtered.length],
            ].map(([label, value]) => (
              <div key={t(String(label))} className="rounded-lg border bg-card p-5">
                <p className="text-sm text-muted-foreground">
                  {t(String(label))}
                </p>
                <p className="mt-2 text-3xl font-semibold tabular-nums">
                  {formatNumber(Number(value))}
                </p>
              </div>
            ))}
          </div>

          {selected && (
            <div className="rounded-lg border border-primary/30 bg-card p-5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-3">
                  <div className="rounded-md bg-primary/10 p-3 text-primary">
                    <Database size={22} />
                  </div>
                  <div>
                    <p className="font-semibold">{t("Active batch")}</p>
                    <p className="break-all font-mono text-xs text-muted-foreground">
                      {selected.batch_id}
                    </p>
                  </div>
                </div>

                <button
                  className={buttonClass}
                  onClick={clearBatch}
                >
                  <X size={15} />
                  {t("Clear selection")}
                </button>
              </div>

              <div className="mt-5 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
                {[
                  ['Source', selected.source],
                  ['Format', selected.format],
                  ['Records', formatNumber(selected.total_records)],
                  ['Files', formatNumber(selected.file_count)],
                  ['Size', formatBytes(selected.size_bytes)],
                  ['Created', formatDate(selected.created_at)],
                ].map(([label, value]) => (
                  <div key={t(String(label))}>
                    <p className="text-xs text-muted-foreground">
                      {t(String(label))}
                    </p>
                    <p className="mt-1 text-sm font-medium">
                      {value}
                    </p>
                  </div>
                ))}

                <div>
                  <p className="mb-1 text-xs text-muted-foreground">
                    {t("Landing status")}
                  </p>
                  <StatusBadge status={selected.status} />
                </div>
              </div>

            </div>
          )}

          {activeBatch && !selected && (
            <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-lg border bg-card p-4">
              <p className="text-sm text-warning">
                {t("Selected batch is not available in the current landing list.")}
              </p>
              <button className={buttonClass} onClick={clearBatch}>
                {t("Clear selection")}
              </button>
            </div>
          )}

          <div className="overflow-hidden rounded-lg border bg-card">
            <div className="flex flex-wrap items-center gap-3 p-4">
              <div className="relative min-w-48 flex-1">
                <Search
                  size={16}
                  className="absolute left-3 top-2.5 text-muted-foreground"
                />
                <input
                  aria-label={t("Search batches")}
                  placeholder={t("Search batch ID or source...")}
                  value={search}
                  onChange={event => {
                    setSearch(event.target.value)
                    setPage(0)
                  }}
                  className={`${inputClass} w-full pl-9`}
                />
              </div>

              <select
                aria-label={t("Filter by source")}
                value={source}
                className={inputClass}
                onChange={event => {
                  setSource(event.target.value)
                  setPage(0)
                }}
              >
                <option value="">{t("All sources")}</option>
                {sources.map(value => (
                  <option key={value} value={value}>
                    {value}
                  </option>
                ))}
              </select>

              <select
                aria-label={t("Sort batches")}
                value={sort}
                className={inputClass}
                onChange={event => {
                  setSort(event.target.value)
                  setPage(0)
                }}
              >
                <option value="newest">{t("Newest first")}</option>
                <option value="oldest">{t("Oldest first")}</option>
                <option value="records">{t("Most records")}</option>
                <option value="size">{t("Largest size")}</option>
              </select>
            </div>

            {visible.length === 0 ? (
              <QueryState
                state="empty"
                message={t("No batches match the current filters.")}
              />
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full whitespace-nowrap text-left text-sm">
                  <thead className="border-y bg-muted/40 text-xs text-muted-foreground">
                    <tr>
                      {[
                        'Batch ID', 'Source', 'Format',
                        'Records', 'Files', 'Size',
                        'Created', 'Status', 'Action',
                      ].map(label => (
                        <th key={t(String(label))} className="px-4 py-3 font-medium">
                          {t(String(label))}
                        </th>
                      ))}
                    </tr>
                  </thead>

                  <tbody>
                    {visible.map(batch => {
                      const isActive =
                        selected?.batch_id === batch.batch_id &&
                        selected?.source === batch.source

                      return (
                        <tr
                          key={`${batch.source}:${batch.batch_id}`}
                          className={`border-b last:border-0 ${
                            isActive
                              ? 'bg-primary/5'
                              : 'hover:bg-muted/30'
                          }`}
                        >
                          <td className="px-4 py-3 font-mono text-xs">
                            <button
                              title={batch.batch_id}
                              className="text-primary hover:underline"
                              onClick={() => choose(batch)}
                            >
                              {batch.batch_id.slice(0, 12)}
                            </button>
                          </td>
                          <td className="px-4 py-3">{batch.source}</td>
                          <td className="px-4 py-3">{batch.format}</td>
                          <td className="px-4 py-3 tabular-nums">
                            {formatNumber(batch.total_records)}
                          </td>
                          <td className="px-4 py-3">
                            {formatNumber(batch.file_count)}
                          </td>
                          <td className="px-4 py-3">
                            {formatBytes(batch.size_bytes)}
                          </td>
                          <td className="px-4 py-3 text-muted-foreground">
                            {formatDate(batch.created_at)}
                          </td>
                          <td className="px-4 py-3">
                            <StatusBadge status={batch.status} />
                          </td>
                          <td className="px-4 py-3">
                            <button
                              className={buttonClass}
                              disabled={isActive}
                              onClick={() => choose(batch)}
                            >
                              {isActive ? t('Selected') : t('Select')}
                            </button>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            )}

            <div className="flex flex-wrap items-center justify-between gap-3 border-t p-4">
              <p className="text-xs text-muted-foreground">
                {t('{{start}} – {{end}} of {{total}} batches', {
                  start: formatNumber(
                    filtered.length === 0
                      ? 0
                      : currentPage * PAGE_SIZE + 1,
                  ),
                  end: formatNumber(
                    Math.min(
                      (currentPage + 1) * PAGE_SIZE,
                      filtered.length,
                    ),
                  ),
                  total: formatNumber(filtered.length),
                })}
              </p>

              <div className="flex items-center gap-2">
                <button
                  aria-label={t("Previous page")}
                  className={buttonClass}
                  disabled={currentPage === 0}
                  onClick={() => setPage(currentPage - 1)}
                >
                  <ChevronLeft size={16} />
                </button>
                <span className="text-xs">
                  {currentPage + 1} / {pageCount}
                </span>
                <button
                  aria-label={t("Next page")}
                  className={buttonClass}
                  disabled={currentPage + 1 >= pageCount}
                  onClick={() => setPage(currentPage + 1)}
                >
                  <ChevronRight size={16} />
                </button>
              </div>
            </div>
          </div>
        </>
      )}
    </section>
  )
}


async function resetAllBatches() {
  if (!window.confirm(
    "Delete all B1–B5 data? This cannot be undone."
  )) return;

  try {
    const response = await fetch(
      "/api/v1/batches/reset-all?confirm=DELETE_ALL",
      { method: "POST" }
    );

    if (!response.ok) {
      const error = await response.json();
      throw new Error(error.detail || "Reset failed");
    }

    window.location.reload();
  } catch (error) {
    window.alert(
      error instanceof Error ? error.message : "Reset failed"
    );
  }
}
