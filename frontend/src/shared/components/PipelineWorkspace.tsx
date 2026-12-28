import { useTranslation } from 'react-i18next'
import type { ReactNode } from 'react'
import { Link, useLocation } from 'react-router-dom'
import {
  Database, GitMerge, ShieldCheck,
  Wrench, Award, ArrowRight,
} from 'lucide-react'
import { useActiveBatch } from '../hooks/use-active-batch'
import { useBatchDetail } from '../../api/hooks/use-batches'
import { PageHeader } from './PageHeader'
import { QueryState } from './QueryState'

const stages = [
  { id: 'B1', label: 'Ingestion', path: '/ingestion', icon: Database },
  { id: 'B2', label: 'Harmonization', path: '/harmonization', icon: GitMerge },
  { id: 'B3', label: 'Data Quality', path: '/quality', icon: ShieldCheck },
  { id: 'B4', label: 'Correction', path: '/correction', icon: Wrench },
  { id: 'B5', label: 'Gold Registry', path: '/gold', icon: Award },
]

interface Props {
  title: string
  description: string
  children: ReactNode
  requiresBatch?: boolean
  actions?: ReactNode
}

export function PipelineWorkspace({
  title,
  description,
  children,
  requiresBatch = true,
  actions,
}: Props) {
  const { t } = useTranslation()
  const { pathname } = useLocation()
  const { activeBatch, batchPath } = useActiveBatch()

  const detail = useBatchDetail(
    activeBatch?.source ?? '',
    activeBatch?.batchId ?? '',
  )

  return (
    <section className="space-y-6">
      <PageHeader
        title={t(title)}
        description={t(description)}
        actions={actions}
      />

      <nav
        aria-label={t('Data pipeline stages')}
        className="grid gap-2 rounded-lg border bg-card p-3 sm:grid-cols-5"
      >
        {stages.map(({ id, label, path, icon: Icon }) => {
          const active = pathname === path

          return (
            <Link
              key={id}
              to={batchPath(path)}
              aria-current={active ? 'page' : undefined}
              className={`flex items-center gap-3 rounded-md border p-3 ${
                active
                  ? 'border-primary/30 bg-primary/10 text-primary'
                  : 'border-transparent hover:bg-muted'
              }`}
            >
              <Icon size={20} className="shrink-0" />
              <div className="min-w-0">
                <p className="text-xs text-muted-foreground">{id}</p>
                <p className="truncate text-sm font-medium">{t(label)}</p>
              </div>
            </Link>
          )
        })}
      </nav>

      {activeBatch && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border bg-card px-5 py-4">
          <div className="flex items-center gap-3">
            <Database size={20} className="text-primary" />
            <div>
              <p className="text-xs text-muted-foreground">{t('Active batch')}</p>
              <p className="text-sm font-medium">{activeBatch.source}</p>
              <p className="break-all font-mono text-xs text-muted-foreground">
                {activeBatch.batchId}
              </p>
            </div>
          </div>

          <Link
            to={batchPath('/batches')}
            className="flex items-center gap-2 text-sm text-primary"
          >
            {t('Change batch')} <ArrowRight size={15} />
          </Link>
        </div>
      )}

      {requiresBatch && !activeBatch ? (
        <div className="rounded-lg border bg-card p-10 text-center">
          <Database
            size={36}
            className="mx-auto mb-4 text-muted-foreground"
          />
          <h2 className="text-lg font-semibold">{t('Select a batch')}</h2>
          <p className="mt-2 text-sm text-muted-foreground">
            {t('Choose a source batch before accessing this workspace.')}
          </p>
          <Link
            to="/batches"
            className="mt-5 inline-flex items-center gap-2 rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground"
          >
            {t('Browse batches')} <ArrowRight size={15} />
          </Link>
        </div>
      ) : requiresBatch && detail.isPending ? (
        <QueryState state="loading" />
      ) : requiresBatch && detail.isError ? (
        <QueryState
          state="error"
          message="Unable to verify the selected batch."
          onRetry={() => void detail.refetch()}
        />
      ) : children}
    </section>
  )
}
