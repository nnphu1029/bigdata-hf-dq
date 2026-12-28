import { useTranslation } from 'react-i18next'
import { useIngestionStore } from '../../stores/ingestion'
import { PipelineJobMonitor } from '../../shared/components/PipelineJobMonitor'
import { useRef, useState } from 'react'
import {
  Database, UploadCloud, FlaskConical,
  Play, LoaderCircle, FileText, CheckCircle2,
} from 'lucide-react'
import { useQueryClient } from '@tanstack/react-query'
import { PipelineWorkspace } from '../../shared/components/PipelineWorkspace'
import { useActiveBatch } from '../../shared/hooks/use-active-batch'
import {
  useUploadFiles,
  useSubmitIngestion,
  usePipelineStatus,
} from '../../api/hooks/use-ingestion'
import type {
  IngestionRequest,
} from '../../api/services/ingestion'
import { formatBytes } from '../../shared/utils/format'

type Method = 'synthetic' | 'upload' | 'existing'
type Preset = NonNullable<IngestionRequest['preset']>
type Mode = NonNullable<IngestionRequest['mode']>
type Phase = 'bronze' | 'all'

const methods = [
  {
    id: 'synthetic' as const,
    label: "Synthetic Data",
    description: "Generate reproducible demonstration datasets.",
    icon: FlaskConical,
  },
  {
    id: 'upload' as const,
    label: "Upload Files",
    description: "Register source files in the Landing layer.",
    icon: UploadCloud,
  },
  {
    id: 'existing' as const,
    label: "Existing Batch",
    description: "Process a previously registered dataset.",
    icon: Database,
  },
]

const presets: { value: Preset; label: string }[] = [
  { value: 'vn_hospital', label: "Vietnamese Hospital" },
  { value: 'eu_si_hospital', label: "European Hospital (SI)" },
  { value: 'compact_jsonl', label: "Compact JSONL" },
  { value: 'unseen_vn_abbrev', label: "Vietnamese Abbreviations" },
  { value: 'header_blind', label: "Header Blind" },
]

const fieldClass =
  'mt-2 h-10 w-full rounded-md border bg-background px-3 text-sm'

export default function Page() {
  const { t } = useTranslation()
  const { activeBatch, selectBatch } = useActiveBatch()
  const queryClient = useQueryClient()

  const upload = useUploadFiles()
  const submit = useSubmitIngestion()

  const [method, setMethod] = useState<Method>(
    activeBatch ? 'existing' : 'synthetic',
  )

  const [preset, setPreset] = useState<Preset>('vn_hospital')
  const [n, setN] = useState(1000)
  const [seed, setSeed] = useState(44)
  const [source, setSource] = useState('')
  const [files, setFiles] = useState<File[]>([])
  const [phase, setPhase] = useState<Phase>('bronze')
  const [mode, setMode] = useState<Mode>('heuristic')

  const run = useIngestionStore(state => state.run)
  const setRun = useIngestionStore(state => state.setRun)
  const [uploadedBatch, setUploadedBatch] = useState<{
    source: string
    batch_id: string
  } | null>(null)

  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const submission = useRef<{
    payload: string
    key: string
  } | null>(null)

  const lock = useRef(false)

  const status = usePipelineStatus(
    run?.dag_id ?? '',
    run?.run_id ?? '',
  )

  const running = Boolean(run && !status.data?.terminal)
  const disabled = busy || running

  async function start() {
    if (lock.current || disabled) return

    setError('')
    lock.current = true
    setBusy(true)

    try {
      let body: IngestionRequest

      if (method === 'synthetic') {
        if (!Number.isInteger(n) || n < 1 || n > 100000) {
          throw new Error('Record count must be between 1 and 100,000.')
        }

        if (!Number.isInteger(seed) || seed < 0 || seed > 999999999) {
          throw new Error('Seed must be between 0 and 999,999,999.')
        }

        body = {
          uploaded: false,
          preset,
          n,
          seed,
          phase,
          mode,
        }
      } else {
        let batch = method === 'upload'
          ? uploadedBatch
          : activeBatch
            ? {
                source: activeBatch.source,
                batch_id: activeBatch.batchId,
              }
            : null

        if (method === 'upload' && !batch) {
          if (!/^[A-Za-z0-9_-]{1,128}$/.test(source)) {
            throw new Error('Enter a valid source identifier.')
          }

          if (!files.length) {
            throw new Error('Select at least one source file.')
          }

          batch = await upload.mutateAsync({ source, files })
          setUploadedBatch(batch)

          selectBatch({
            source: batch.source,
            batchId: batch.batch_id,
          })

          void queryClient.invalidateQueries({
            queryKey: ['batches'],
          })
        }

        if (!batch) {
          throw new Error('Select an existing batch first.')
        }

        body = {
          uploaded: true,
          source: batch.source,
          batch_id: batch.batch_id,
          phase,
          mode,
        }
      }

      const payload = JSON.stringify(body)

      if (submission.current?.payload !== payload) {
        submission.current = {
          payload,
          key: crypto.randomUUID(),
        }
      }

      const result = await submit.mutateAsync({
        body,
        idempotencyKey: submission.current.key,
      })

      setRun(result)
      submission.current = null
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : t("Unable to submit ingestion."),
      )
    } finally {
      lock.current = false
      setBusy(false)
    }
  }

  return (
    <PipelineWorkspace
      title="Ingestion"
      description="Register source datasets and prepare the Bronze layer."
      requiresBatch={false}
    >
      <div className="grid gap-4 lg:grid-cols-3">
        {methods.map(({ id, label, description, icon: Icon }) => (
          <button
            key={id}
            disabled={disabled}
            onClick={() => setMethod(id)}
            aria-pressed={method === id}
            className={`rounded-lg border bg-card p-5 text-left ${
              method === id
                ? 'border-primary ring-1 ring-primary'
                : 'hover:border-primary/40'
            } disabled:opacity-60`}
          >
            <Icon size={24} className="mb-4 text-primary" />
            <h2 className="font-semibold">{t(String(label))}</h2>
            <p className="mt-2 text-sm text-muted-foreground">
              {t(description)}
            </p>
          </button>
        ))}
      </div>

      <div className="grid gap-4 xl:grid-cols-3">
        <fieldset
          disabled={disabled}
          className="min-w-0 space-y-5 rounded-lg border bg-card p-6 xl:col-span-2"
        >
          <h2 className="text-lg font-semibold">
            {t("Source configuration")}
          </h2>

          {method === 'synthetic' && (
            <>
              <label className="block text-sm font-medium">
                {t("Dataset preset")}
                <select
                  className={fieldClass}
                  value={preset}
                  onChange={e => setPreset(e.target.value as Preset)}
                >
                  {presets.map(item => (
                    <option key={item.value} value={item.value}>
                      {t(item.label)}
                    </option>
                  ))}
                </select>
              </label>

              <div className="grid gap-4 sm:grid-cols-2">
                <label className="text-sm font-medium">
                  {t("Record count")}
                  <input
                    type="number"
                    min={1}
                    max={100000}
                    className={fieldClass}
                    value={Number.isNaN(n) ? '' : n}
                    onChange={e => setN(e.target.valueAsNumber)}
                  />
                </label>

                <label className="text-sm font-medium">
                  {t("Random seed")}
                  <input
                    type="number"
                    min={0}
                    max={999999999}
                    className={fieldClass}
                    value={Number.isNaN(seed) ? '' : seed}
                    onChange={e => setSeed(e.target.valueAsNumber)}
                  />
                </label>
              </div>
            </>
          )}

          {method === 'upload' && (
            <>
              <label className="block text-sm font-medium">
                {t("Source identifier")}
                <input
                  className={fieldClass}
                  placeholder="hospital_demo"
                  maxLength={128}
                  value={source}
                  disabled={Boolean(uploadedBatch)}
                  onChange={e => setSource(e.target.value)}
                />
              </label>

              <label className="block cursor-pointer rounded-lg border border-dashed p-8 text-center">
                <UploadCloud
                  size={32}
                  className="mx-auto mb-3 text-primary"
                />
                <p className="text-sm font-medium">
                  {t("Select source files")}
                </p>
                <input
                  type="file"
                  multiple
                  disabled={Boolean(uploadedBatch)}
                  className="mt-4 max-w-full text-sm"
                  onChange={e => setFiles(
                    Array.from(e.target.files ?? []),
                  )}
                />
              </label>

              {files.map((file, index) => (
                <div
                  key={`${file.name}:${index}`}
                  className="flex items-center gap-3 rounded-md border p-3 text-sm"
                >
                  <FileText size={16} className="shrink-0" />
                  <span className="flex-1 truncate">{file.name}</span>
                  <span className="text-muted-foreground">
                    {formatBytes(file.size)}
                  </span>
                </div>
              ))}

              {uploadedBatch && (
                <div className="space-y-3 rounded-md bg-primary/5 p-4">
                  <p className="flex items-center gap-2 text-sm text-success">
                    <CheckCircle2 size={16} />
                    {t("Landing upload completed")}
                  </p>
                  <p className="break-all font-mono text-xs">
                    {uploadedBatch.batch_id}
                  </p>
                  <button
                    className="text-sm text-primary underline"
                    onClick={() => {
                      setUploadedBatch(null)
                      setFiles([])
                      submission.current = null
                    }}
                  >
                    {t("Prepare another upload")}
                  </button>
                </div>
              )}
            </>
          )}

          {method === 'existing' && (
            <div className="rounded-md border p-4 text-sm">
              {activeBatch ? (
                <>
                  <p className="font-medium">{activeBatch.source}</p>
                  <p className="mt-2 break-all font-mono text-xs text-muted-foreground">
                    {activeBatch.batchId}
                  </p>
                </>
              ) : (
                <p className="text-warning">
                  {t("Select a batch from Data Batches first.")}
                </p>
              )}
            </div>
          )}

          <div className="grid gap-4 border-t pt-5 sm:grid-cols-2">
            <label className="text-sm font-medium">
              {t("Processing phase")}
              <select
                className={fieldClass}
                value={phase}
                onChange={e => setPhase(e.target.value as Phase)}
              >
                <option value="bronze">Landing → Bronze</option>
                <option value="all">{t("Bronze + Mapping proposals")}</option>
              </select>
            </label>

            <label className="text-sm font-medium">
              {t("Mapping mode")}
              <select
                className={fieldClass}
                value={mode}
                disabled={phase === 'bronze'}
                onChange={e => setMode(e.target.value as Mode)}
              >
                <option value="heuristic">{t("Heuristic")}</option>
                <option value="hybrid">{t("Hybrid")}</option>
                <option value="decision_only">{t("Decision only")}</option>
                <option value="llm_only">{t("LLM only")}</option>
              </select>
            </label>
          </div>
        </fieldset>

        <div className="space-y-4">
          <div className="rounded-lg border bg-card p-5">
            <h2 className="text-lg font-semibold">{t("Execution summary")}</h2>

            <dl className="mt-5 space-y-4 text-sm">
              <div>
                <dt className="text-muted-foreground">{t("Input method")}</dt>
                <dd className="mt-1 font-medium">
                  {t(methods.find(item => item.id === method)?.label ?? '')}
                </dd>
              </div>

              <div>
                <dt className="text-muted-foreground">{t("Target layer")}</dt>
                <dd className="mt-1 font-medium">Bronze</dd>
              </div>

              <div>
                <dt className="text-muted-foreground">{t("Processing engine")}</dt>
                <dd className="mt-1 font-medium">Spark / Airflow</dd>
              </div>

              <div>
                <dt className="text-muted-foreground">{t("Processing phase")}</dt>
                <dd className="mt-1 font-medium">{t(phase)}</dd>
              </div>
            </dl>

            <button
              disabled={
                disabled ||
                (method === 'existing' && !activeBatch)
              }
              onClick={() => void start()}
              className="mt-6 flex w-full items-center justify-center gap-2 rounded-md bg-primary px-4 py-3 text-sm font-medium text-primary-foreground disabled:opacity-50"
            >
              {disabled
                ? <LoaderCircle size={16} className="animate-spin" />
                : <Play size={16} />}
              {busy
                ? t("Submitting...")
                : running
                  ? t("Pipeline running")
                  : t("Start ingestion")}
            </button>

            {error && (
              <p role="alert" className="mt-4 text-sm text-error">
                {t(error)}
              </p>
            )}
          </div>

          <div className="rounded-lg border bg-card p-5">
            <h3 className="font-semibold">{t("Processing notes")}</h3>
            <p className="mt-2 text-sm leading-relaxed text-muted-foreground">
              {t("Source files are registered in Landing before Bronze processing. Mapping proposals require a separate review before harmonization.")}
            </p>
          </div>
        </div>
      </div>

      {run && (
        <div className="rounded-lg border bg-card p-5">
          <h2 className="text-lg font-semibold">{t("Ingestion run")}</h2>
          <p className="mt-2 break-all font-mono text-xs text-muted-foreground">
            {run.run_id}
          </p>

          <div className="mt-4 flex items-center justify-between text-sm">
            <span>{t(status.data?.state ?? run.state)}</span>
            <span>{status.data?.progress.percent ?? '—'}%</span>
          </div>

          <progress
            aria-label={t("Ingestion progress")}
            className="mt-2 h-3 w-full accent-primary"
            max={100}
            value={status.data?.progress.percent}
          />

          {status.data && (
            <PipelineJobMonitor status={status.data} />
          )}

          {status.isError && (
            <div role="alert" className="mt-3 text-sm text-warning">
              {t("Unable to refresh job status.")}
              <button
                className="ml-2 underline"
                onClick={() => void status.refetch()}
              >
                Retry
              </button>
            </div>
          )}

          {status.data?.state === 'success' &&
            status.data.terminal && (
            <button
              className="mt-4 rounded-md border px-4 py-2 text-sm text-primary"
              onClick={() => {
                selectBatch({
                  source: run.source,
                  batchId: run.batch_id,
                })

                void queryClient.invalidateQueries({
                  queryKey: ['batches'],
                })
              }}
            >
              {t("Select processed batch")}
            </button>
          )}
        </div>
      )}
    </PipelineWorkspace>
  )
}
