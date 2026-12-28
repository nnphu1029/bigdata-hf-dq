import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useServingSummary } from '@/api/hooks/use-dq-serving'
import type { DQManifest } from '@/api/services/data-quality'
import { DQOverview } from './DQOverview'
import { DQFindings } from './DQFindings'
import { DQGroups } from './DQGroups'
import { DQTableMetrics } from './DQTableMetrics'

const tabs = [
  { id: 'overview', label: 'Overview' },
  { id: 'findings', label: 'Findings' },
  { id: 'rules', label: 'Rule-based', engine: 'SPARK_SQL' },
  { id: 'iqr', label: 'IQR', engine: 'IQR' },
  { id: 'psi', label: 'PSI', engine: 'PSI' },
  { id: 'if', label: 'Isolation Forest', engine: 'ISOLATION_FOREST' },
  { id: 'groups', label: 'Issue groups' },
  { id: 'tables', label: 'OMOP tables' },
] as const

type TabId = typeof tabs[number]['id']

export function DQResultsWorkspace({
  manifest,
}: {
  manifest: DQManifest
}) {
  const { t } = useTranslation()
  const [tab, setTab] = useState<TabId>('overview')
  const runId = manifest.dq_run_id
  const serving = useServingSummary(runId)

  const ready = serving.isSuccess
    && serving.data.dq_run_id === runId
    && serving.data.source === manifest.source
    && serving.data.batch_id === manifest.batch_id
    && serving.data.approval_id === manifest.approval_id
    && serving.data.attempt_id === manifest.attempt_id
    && serving.data.publication_sha256 === manifest.publication_sha256
    && serving.data.partial === manifest.partial

  const selected = tabs.find(item => item.id === tab)

  return (
    <div className="space-y-4">
      <section className="flex flex-wrap items-center justify-between gap-3 rounded-lg border bg-card p-4">
        <div>
          <h2 className="font-semibold">
            {t('Data quality results')}
          </h2>
          <p className="mt-1 break-all font-mono text-xs text-muted-foreground">
            {runId}
          </p>
        </div>

        <div className="flex items-center gap-3">
          <span className={`rounded-md px-3 py-1.5 text-xs font-medium ${
            ready
              ? 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-400'
              : 'bg-amber-500/10 text-amber-700 dark:text-amber-400'
          }`}>
            {t(ready
              ? 'Serving ready'
              : serving.isPending
                ? 'Checking serving results...'
                : 'Serving unavailable or unverified')}
          </span>

          <button
            className="rounded-md border px-3 py-1.5 text-sm hover:bg-muted disabled:opacity-40"
            disabled={serving.isFetching}
            onClick={() => void serving.refetch()}
          >
            {t('Refresh')}
          </button>
        </div>
      </section>

      <nav
        aria-label={t('Data quality results')}
        className="flex gap-1 overflow-x-auto rounded-lg border bg-card p-1.5"
      >
        {tabs.map(item => (
          <button
            key={item.id}
            type="button"
            aria-pressed={tab === item.id}
            onClick={() => setTab(item.id)}
            className={`whitespace-nowrap rounded-md px-4 py-2.5 text-sm font-medium transition-colors ${
              tab === item.id
                ? 'bg-primary text-primary-foreground'
                : 'text-muted-foreground hover:bg-muted hover:text-foreground'
            }`}
          >
            {t(item.label)}
          </button>
        ))}
      </nav>

      {tab === 'overview' ? (
        <DQOverview manifest={manifest}/>
      ) : !ready ? (
        <section className="rounded-lg border bg-card p-6">
          <h3 className="font-medium">
            {t('Detailed results are not available yet.')}
          </h3>
          <p className="mt-2 text-sm text-muted-foreground">
            {t('Verified serving results are required to display details.')}
          </p>
        </section>
      ) : tab === 'groups' ? (
        <DQGroups key={runId} runId={runId}/>
      ) : tab === 'tables' ? (
        <DQTableMetrics runId={runId}/>
      ) : (
        <DQFindings
          key={`${runId}:${tab}`}
          runId={runId}
          fixedEngine={
            selected && 'engine' in selected
              ? selected.engine
              : undefined
          }
        />
      )}
    </div>
  )
}
