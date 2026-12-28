import { useTranslation } from 'react-i18next'
import { SilverExecutionPanel } from './SilverExecutionPanel'
import { useApprovalHistory } from '../../api/hooks/use-harmonization-history'
import { BatchApprovalPanel } from './BatchApprovalPanel'
import { useEffect, useRef, useState } from 'react'
import { GitMerge, Database, AlertTriangle, Columns3 } from 'lucide-react'
import { useQueryClient } from '@tanstack/react-query'
import { PipelineWorkspace } from '../../shared/components/PipelineWorkspace'
import { PipelineJobMonitor } from '../../shared/components/PipelineJobMonitor'
import { MetricCard } from '../../shared/components/MetricCard'
import { QueryState } from '../../shared/components/QueryState'
import { useActiveBatch } from '../../shared/hooks/use-active-batch'
import {
  useMappingProposals,
  useMappingProposal,
  useMappingDataset,
} from '../../api/hooks/use-harmonization'
import {
  useSubmitIngestion,
  usePipelineStatus,
} from '../../api/hooks/use-ingestion'
import type {
  IngestionRequest,
  IngestionResponse,
} from '../../api/services/ingestion'
import { formatDate, formatNumber } from '../../shared/utils/format'

type Mode = NonNullable<IngestionRequest['mode']>

const fieldClass =
  'h-10 rounded-md border bg-background px-3 text-sm'

function MappingWorkspace({
  source,
  batchId,
}: {
  source: string
  batchId: string
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const submit = useSubmitIngestion()

  const [mode, setMode] = useState<Mode>('heuristic')
  const [run, setRun] = useState<IngestionResponse | null>(null)
  const [proposalId, setProposalId] = useState('')
  const [datasetId, setDatasetId] = useState('')
  const [cursor, setCursor] = useState<string>()
  const [reviewOnly, setReviewOnly] = useState(false)
  const [tab, setTab] = useState<'mapping' | 'profile'>('mapping')
  const [error, setError] = useState('')
  const approvalHistory = useApprovalHistory(source, batchId)
  const [approvalId, setApprovalId] = useState('')


  const submission = useRef<{ mode: Mode; key: string } | null>(null)
  const lock = useRef(false)

  const proposals = useMappingProposals(source, batchId, cursor)

  const selectedProposal =
    proposalId || proposals.data?.proposals[0]?.proposal_id || ''

  const availableApprovals =
    approvalHistory.data?.approvals.filter(
      item => item.batch_proposal_id === selectedProposal,
    ) ?? []

  const selectedApproval =
    availableApprovals.find(item => item.approval_id === approvalId)
    ?? availableApprovals[0]

  const proposal = useMappingProposal(
    source, batchId, selectedProposal,
  )

  const selectedDataset =
    datasetId || proposal.data?.datasets[0]?.dataset_id || ''

  const dataset = useMappingDataset(
    source, batchId, selectedProposal, selectedDataset,
  )

  const status = usePipelineStatus(
    run?.dag_id ?? '',
    run?.run_id ?? '',
  )

  const running = Boolean(run && !status.data?.terminal)
  const completed = status.data?.terminal &&
    status.data.state === 'success'

  useEffect(() => {
    if (completed) {
      void queryClient.invalidateQueries({
        queryKey: ['mapping', source, batchId],
      })
    }
  }, [completed, queryClient, source, batchId])

  async function generate() {
    if (lock.current || running) return

    lock.current = true
    setError('')

    try {
      if (submission.current?.mode !== mode) {
        submission.current = {
          mode,
          key: crypto.randomUUID(),
        }
      }

      const result = await submit.mutateAsync({
        body: {
          uploaded: true,
          source,
          batch_id: batchId,
          phase: 'mapping',
          mode,
        },
        idempotencyKey: submission.current.key,
      })

      setRun(result)
      submission.current = null
    } catch (err) {
      setError(err instanceof Error ? err.message : t("Submission failed"))
    } finally {
      lock.current = false
    }
  }

  return (
    <div className="space-y-5">
      <div className="rounded-lg border bg-card p-5">
        <h2 className="text-lg font-semibold">{t("Generate mapping proposals")}</h2>
        <p className="mt-2 text-sm text-muted-foreground">
          {t("Analyze Bronze metadata and propose semantic mappings. Existing Bronze data will be reused.")}
        </p>

        <div className="mt-4 flex flex-wrap items-center gap-3">
          <select
            aria-label={t("Mapping mode")}
            className={fieldClass}
            value={mode}
            disabled={running || submit.isPending}
            onChange={e => setMode(e.target.value as Mode)}
          >
            <option value="heuristic">{t("Heuristic")}</option>
            <option value="hybrid">{t("Hybrid")}</option>
            <option value="decision_only">{t("Decision only")}</option>
            <option value="llm_only">{t("LLM only")}</option>
          </select>

          <button
            disabled={running || submit.isPending}
            onClick={() => void generate()}
            className="flex items-center gap-2 rounded-md bg-primary px-4 py-2.5 text-sm font-medium text-primary-foreground disabled:opacity-50"
          >
            <GitMerge size={16} />
            {running ? t("Mapping in progress") : submit.isPending
              ? t("Submitting...") : t("Generate proposals")}
          </button>
        </div>

        {error && <p role="alert" className="mt-3 text-sm text-error">{t(error)}</p>}

        {run && (
          <div className="mt-4 rounded-md border p-4">
            <p className="break-all font-mono text-xs">{run.run_id}</p>
            <p className="mt-2 text-sm">
              {t("State:")} {t(status.data?.state ?? run.state)}
            </p>

            {status.data && <PipelineJobMonitor status={status.data} />}

            {status.isError && (
              <button
                className="mt-3 text-sm text-warning underline"
                onClick={() => void status.refetch()}
              >
                {t("Status unavailable — retry")}
              </button>
            )}

            {completed && run.proposal_id && (
              <button
                className="mt-3 text-sm text-primary underline"
                onClick={() => {
                  setProposalId(run.proposal_id ?? '')
                  setDatasetId('')
                }}
              >
                {t("Open generated proposal")}
              </button>
            )}
          </div>
        )}
      </div>

      <div className="rounded-lg border bg-card p-5">
        <h2 className="text-lg font-semibold">{t("Published proposals")}</h2>

        {proposals.isPending ? (
          <QueryState state="loading" />
        ) : proposals.isError ? (
          <QueryState
            state="error"
            message={t("Unable to load mapping proposals.")}
            onRetry={() => void proposals.refetch()}
          />
        ) : !proposals.data.proposals.length ? (
          <QueryState state="empty" message={t("No published proposals yet.")} />
        ) : (
          <div className="mt-4 flex flex-wrap items-center gap-3">
            <select
              aria-label={t("Select proposal")}
              className={fieldClass + ' max-w-full'}
              value={selectedProposal}
              onChange={e => {
                setProposalId(e.target.value)
                setDatasetId('')
              }}
            >
              {proposals.data.proposals.map(item => (
                <option key={item.proposal_id} value={item.proposal_id}>
                  {item.proposal_id.slice(0, 12)} · {t(item.mode)} · {formatDate(item.published_at)}
                </option>
              ))}
              {selectedProposal &&
                !proposals.data.proposals.some(
                  item => item.proposal_id === selectedProposal,
                ) && (
                <option value={selectedProposal}>{selectedProposal}</option>
              )}
            </select>

            {cursor && (
              <button
                className="text-sm text-primary"
                onClick={() => {
                  setCursor(undefined)
                  setProposalId('')
                  setDatasetId('')
                }}
              >
                {t("First page")}
              </button>
            )}

            {proposals.data.next_cursor && (
              <button
                className="text-sm text-primary"
                onClick={() => {
                  setCursor(proposals.data.next_cursor ?? undefined)
                  setProposalId('')
                  setDatasetId('')
                }}
              >
                {t("Next page")}
              </button>
            )}
          </div>
        )}
      </div>

      {selectedProposal && proposal.isPending && <QueryState state="loading" />}

      {proposal.isError && (
        <QueryState
          state="error"
          message={t("Unable to load proposal details.")}
          onRetry={() => void proposal.refetch()}
        />
      )}

      {proposal.data && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard
              label={t("Datasets")}
              value={formatNumber(proposal.data.dataset_count)}
              description="Published mapping datasets"
              icon={Database}
            />
            <MetricCard
              label={t("Source columns")}
              value={formatNumber(proposal.data.total_columns)}
              description="Analyzed source columns"
              icon={Columns3}
            />
            <MetricCard
              label={t("Needs review")}
              value={formatNumber(proposal.data.total_needs_review)}
              description={t('{{rate}}% review rate', { rate: (proposal.data.review_rate * 100).toFixed(1) })}
              icon={GitMerge}
            />
            <MetricCard
              label={t("Conflicts")}
              value={formatNumber(proposal.data.total_conflicts)}
              description="Detected mapping conflicts"
              icon={AlertTriangle}
            />
          </div>

          {approvalHistory.isError ? (
            <QueryState
              state="error"
              message={t("Unable to verify approval history. Execution is blocked.")}
              onRetry={() => void approvalHistory.refetch()}
            />
          ) : approvalHistory.isPending || approvalHistory.isFetching ? (
            <QueryState state="loading" />
          ) : selectedApproval ? (
            <>
              <section className="space-y-4 rounded-lg border bg-card p-5">
                <h2 className="text-lg font-semibold">
                  {t("Human review & approval")}
                </h2>

                <label className="block space-y-2 text-sm">
                  <span>{t("Published approval")}</span>
                  <select
                    className={fieldClass + ' w-full'}
                    value={selectedApproval.approval_id}
                    onChange={e => setApprovalId(e.target.value)}
                  >
                    {availableApprovals.map(item => (
                      <option
                        key={item.approval_id}
                        value={item.approval_id}
                      >
                        {item.approval_id.slice(0, 12)}
                        {' · '}{formatDate(item.published_at)}
                        {' · '}{item.reviewer}
                      </option>
                    ))}
                  </select>
                </label>

                <div className="space-y-2 rounded-md border bg-success/5 p-4">
                  <p className="font-medium text-success">
                    {t("Mapping approval verified")}
                  </p>

                  <p className="break-all font-mono text-xs">
                    {selectedApproval.approval_id}
                  </p>

                  <p className="text-sm text-muted-foreground">
                    {t('{{count}} approved datasets', { count: selectedApproval.dataset_count })}
                  </p>

                  <p className="text-sm text-muted-foreground">
                    {t("Reviewer:")} {selectedApproval.reviewer}
                    {' · '}{t(selectedApproval.reason_code)}
                  </p>

                  <p className="text-xs text-muted-foreground">
                    {t("Recovered from verified backend storage.")}
                  </p>
                </div>
              </section>

              <SilverExecutionPanel
                key={selectedApproval.approval_id}
                approval={selectedApproval}
              />
            </>
          ) : (
            <BatchApprovalPanel
              key={selectedProposal}
              proposal={proposal.data}
              onApproved={receipt => {
                setApprovalId(receipt.approval_id)

                void queryClient.invalidateQueries({
                  queryKey: ['approval-history', source, batchId],
                })

                void queryClient.invalidateQueries({
                  queryKey: ['mapping', source, batchId],
                })
              }}
            />
          )}

          <div className="rounded-lg border bg-card p-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 className="text-lg font-semibold">{t("Dataset inspection")}</h2>

              <select
                aria-label={t("Select dataset")}
                className={fieldClass}
                value={selectedDataset}
                onChange={e => setDatasetId(e.target.value)}
              >
                {proposal.data.datasets.map(item => (
                  <option key={item.dataset_id} value={item.dataset_id}>
                    {item.dataset_id} · {item.format}
                    {item.sheet ? ` · ${item.sheet}` : ''}
                  </option>
                ))}
              </select>
            </div>

            <div className="mt-4 flex gap-2 border-b">
              {(['mapping', 'profile'] as const).map(item => (
                <button
                  key={item}
                  onClick={() => setTab(item)}
                  className={`border-b-2 px-4 py-3 text-sm font-medium ${
                    tab === item
                      ? 'border-primary text-primary'
                      : 'border-transparent text-muted-foreground'
                  }`}
                >
                  {item === 'mapping' ? t("Mapping proposals") : t("Source profile")}
                </button>
              ))}
            </div>

            {dataset.isPending && <QueryState state="loading" />}

            {dataset.isError && (
              <QueryState
                state="error"
                message={t("Unable to load dataset.")}
                onRetry={() => void dataset.refetch()}
              />
            )}

            {dataset.data && tab === 'mapping' && (
              <>
                <label className="my-4 flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={reviewOnly}
                    onChange={e => setReviewOnly(e.target.checked)}
                  />
                  {t("Show columns requiring review or with conflicts")}
                </label>

                <div className="overflow-x-auto">
                  <table className="w-full text-left text-sm">
                    <thead className="bg-muted text-muted-foreground">
                      <tr>
                        {['Source column', 'Semantic slot', 'Target table',
                          'Confidence', 'Decision source', 'Status'].map(label => (
                          <th key={t(String(label))} className="p-3 font-medium">{t(String(label))}</th>
                        ))}
                      </tr>
                    </thead>

                    <tbody className="divide-y">
                      {dataset.data.mappings
                        .filter(item => !reviewOnly || item.needs_review || item.conflict)
                        .map(item => (
                          <tr key={item.source_column}>
                            <td className="p-3 font-mono text-xs">{item.source_column}</td>
                            <td className="p-3">{item.semantic_slot}</td>
                            <td className="p-3">{item.target_table}</td>
                            <td className="p-3">
                              <div className="flex items-center gap-2">
                                <progress
                                  aria-label={t('Confidence for {{column}}', { column: item.source_column })}
                                  className="h-2 w-16 accent-primary"
                                  max={1}
                                  value={item.confidence}
                                />
                                {(item.confidence * 100).toFixed(1)}%
                              </div>
                            </td>
                            <td className="p-3">{item.decided_by}</td>
                            <td className={`p-3 ${
                              item.conflict ? 'text-error'
                                : item.needs_review ? 'text-warning'
                                  : 'text-muted-foreground'
                            }`}>
                              {item.conflict ? t("Conflict")
                                : item.needs_review ? t("Needs review")
                                  : t("Proposed")}
                            </td>
                          </tr>
                        ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}

            {dataset.data && tab === 'profile' && (
              <>
                <div className="my-4 flex flex-wrap gap-4 text-sm text-muted-foreground">
                  <span>{t("Rows:")} {formatNumber(dataset.data.profile.row_count)}</span>
                  <span>{t("Sample:")} {formatNumber(dataset.data.profile.sample_size)}</span>
                  <span>{t("Scope:")} {dataset.data.profile.statistics_scope}</span>
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-left text-sm">
                    <thead className="bg-muted text-muted-foreground">
                      <tr>
                        {['Column', 'Data type', 'Non-null', 'Unique',
                          'Null rate', 'Full null rate'].map(label => (
                          <th key={t(String(label))} className="p-3 font-medium">{t(String(label))}</th>
                        ))}
                      </tr>
                    </thead>

                    <tbody className="divide-y">
                      {dataset.data.profile.columns.map(item => (
                        <tr key={item.name}>
                          <td className="p-3 font-mono text-xs">{item.name}</td>
                          <td className="p-3">{item.inferred_dtype}</td>
                          <td className="p-3">{formatNumber(item.non_null_count)}</td>
                          <td className="p-3">{formatNumber(item.unique_count)}</td>
                          <td className="p-3">{(item.null_rate * 100).toFixed(1)}%</td>
                          <td className="p-3">
                            {item.full_null_rate == null
                              ? 'Unknown'
                              : `${(item.full_null_rate * 100).toFixed(1)}%`}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <p className="mt-4 text-xs text-muted-foreground">
                  {t("Minimized profile metadata. Full anonymization is not assumed.")}
                </p>
              </>
            )}
          </div>
        </>
      )}
    </div>
  )
}

export default function Page() {
  const { activeBatch } = useActiveBatch()

  return (
    <PipelineWorkspace
      title="Harmonization"
      description="Profile source data and review semantic mappings before Silver publication."
    >
      {activeBatch && (
        <MappingWorkspace
          key={`${activeBatch.source}:${activeBatch.batchId}`}
          source={activeBatch.source}
          batchId={activeBatch.batchId}
        />
      )}
    </PipelineWorkspace>
  )
}
