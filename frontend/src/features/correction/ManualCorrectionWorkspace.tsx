import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/api/client'
import type { CorrectionPublication } from '@/api/services/correction'
import { executeCorrection } from '@/api/services/correction-lifecycle'

const kinds = [
  ['MEASUREMENT_UNIT_UNMAPPED', 'Sai đơn vị'],
  ['MEASUREMENT_RESULT_MISSING', 'Thiếu kết quả'],
  ['MEASUREMENT_OUTSIDE_RECORDED_RANGE', 'Ngoài khoảng ghi nhận'],
  ['IQR', 'Ngoại lệ IQR'],
] as const

type Job = {
  run_id: string
  state: string
}

type Candidate = {
  issue_id: string
  record_id: number
  rule_id: string
  kind: string
  status: string
}

type Page = {
  items: Candidate[]
  next_cursor: string | null
}

type Context = {
  context_sha256: string
  candidate: Candidate
  measurement: string
  current_value: number | null
  current_unit: string | null
  source_context: {
    raw_value: unknown
    raw_unit: unknown
  }
  allowed_units: { source_unit: string }[]
}

type Preview = {
  manual_id: string
  proposal_sha256: string
  proposal: {
    ops: {
      column: string
      old: string | null
      new: string | null
    }[]
  }
}

const id = () => Array.from(
  crypto.getRandomValues(new Uint8Array(16)),
  n => n.toString(16).padStart(2, '0'),
).join('')

const button = 'rounded-md border px-3 py-1.5 text-xs hover:bg-muted disabled:opacity-50'
const field = 'w-full rounded-md border bg-background px-2 py-1.5 text-sm'

function useJob(job: Job | null) {
  return useQuery({
    queryKey: ['manual-job', job?.run_id],
    enabled: Boolean(job),
    queryFn: ({ signal }) =>
      api.get<{ state: string }>(
        `/correction-review/manual/jobs/${job?.run_id}`,
        signal,
      ),
    refetchInterval: query =>
      ['success', 'failed'].includes(query.state.data?.state ?? '')
        ? false
        : 3000,
    retry: false,
  })
}

export function ManualCorrectionWorkspace({
  publication,
  enabled,
}: {
  publication: CorrectionPublication
  enabled: boolean
}) {
  const queryClient = useQueryClient()
  const runId = publication.correction_run_id
  const base = `/correction-review/${runId}/manual`
  const manifest_sha256 = publication.manifest_sha256

  const [selectionId, setSelectionId] = useState(id)
  const [contextId, setContextId] = useState('')
  const [selectionJob, setSelectionJob] = useState<Job | null>(null)
  const [contextJob, setContextJob] = useState<Job | null>(null)
  const [kind, setKind] = useState<string>(kinds[0][0])
  const [cursor, setCursor] = useState<string | null>(null)

  const [value, setValue] = useState('')
  const [reviewer, setReviewer] = useState('')
  const [sourceRef, setSourceRef] = useState('')
  const [reason, setReason] = useState('')
  const [confirmUnit, setConfirmUnit] = useState(false)

  const selectionStatus = useJob(selectionJob)
  const contextStatus = useJob(contextJob)

  const selectionReady = selectionStatus.data?.state === 'success'
  const contextReady = contextStatus.data?.state === 'success'

  const refresh = () => queryClient.invalidateQueries({
    queryKey: ['correction'],
  })

  const prepare = useMutation({
    mutationFn: (selection_id: string) =>
      api.post<Job>(`${base}/selections`, {
        selection_id,
        manifest_sha256,
      }),
    onSuccess: setSelectionJob,
  })

  const candidates = useQuery({
    queryKey: ['manual-candidates', runId, selectionId, kind, cursor],
    enabled: selectionReady,
    queryFn: ({ signal }) => {
      const params = new URLSearchParams({ kind })
      if (cursor) params.set('cursor', cursor)

      return api.get<Page>(
        `${base}/${selectionId}/candidates?${params}`, signal,
      )
    },
  })

  const prepareContext = useMutation({
    mutationFn: ({ issue_id, context_id }: {
      issue_id: string
      context_id: string
    }) => api.post<Job>(
      `${base}/${selectionId}/contexts`,
      { context_id, issue_id, manifest_sha256 },
    ),
    onSuccess: setContextJob,
  })

  const context = useQuery({
    queryKey: ['manual-context', runId, selectionId, contextId],
    enabled: contextReady,
    queryFn: ({ signal }) => api.get<Context>(
      `${base}/${selectionId}/contexts/${contextId}`,
      signal,
    ),
  })

  const preview = useMutation({
    mutationFn: () => api.post<Preview>(
      `${base}/${selectionId}/${contextId}/proposals`,
      {
        manual_id: id(),
        manifest_sha256,
        context_sha256: context.data?.context_sha256,
        value,
        reviewer,
        reason,
        source_ref: sourceRef,
        confirm_existing_unit: confirmUnit,
      },
    ),
  })

  const execute = useMutation({
    mutationFn: () => executeCorrection(
      runId, publication.allow_partial,
    ),
    onSuccess: refresh,
  })

  const decision = useMutation({
    mutationFn: (decision: 'approved_pending_apply' | 'rejected') =>
      api.post(
        `${base}/${selectionId}/${preview.data?.manual_id}/decisions`,
        {
          manifest_sha256,
          proposal_sha256: preview.data?.proposal_sha256,
          decision,
          reviewer,
          reason,
        },
      ),
    onSuccess: (_, action) => {
      void refresh()
      if (action === 'approved_pending_apply') execute.mutate()
    },
  })

  const selectionBusy = prepare.isPending || Boolean(
    selectionJob && !['success', 'failed'].includes(
      selectionStatus.data?.state ?? '',
    ) && !selectionStatus.isError,
  )

  const contextBusy = prepareContext.isPending || Boolean(
    contextJob && !['success', 'failed'].includes(
      contextStatus.data?.state ?? '',
    ) && !contextStatus.isError,
  )

  const locked = !enabled || decision.isPending
    || execute.isPending || decision.isSuccess

  const unitEdit = context.data?.candidate.kind
    === 'MEASUREMENT_UNIT_UNMAPPED'

  const error = prepare.error || selectionStatus.error
    || candidates.error || prepareContext.error || contextStatus.error
    || context.error || preview.error || decision.error || execute.error

  return (
    <details className="border-t px-4 py-3">
      <summary className="cursor-pointer text-sm font-semibold">
        Sửa thủ công
      </summary>

      <div className="mt-3 space-y-3">
        {error && (
          <p role="alert" className="text-xs text-red-600">
            {error.message}
          </p>
        )}

        {!selectionReady ? (
          <button
            type="button"
            className={button}
            disabled={!enabled || selectionBusy}
            onClick={() => {
              const newId = id()
              setSelectionId(newId)
              setSelectionJob(null)
              prepare.mutate(newId)
            }}
          >
            {selectionBusy
              ? 'Đang chuẩn bị ứng viên...'
              : 'Chuẩn bị ứng viên sửa thủ công'}
          </button>
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <select
                className="rounded-md border bg-background px-2 py-1 text-sm"
                value={kind}
                onChange={e => {
                  setKind(e.target.value)
                  setCursor(null)
                }}
              >
                {kinds.map(([key, label]) => (
                  <option key={key} value={key}>{label}</option>
                ))}
              </select>

              <button
                className={button}
                disabled={!cursor}
                onClick={() => setCursor(null)}
              >
                Trang đầu
              </button>

              <button
                className={button}
                disabled={!candidates.data?.next_cursor}
                onClick={() => setCursor(
                  candidates.data?.next_cursor ?? null,
                )}
              >
                Trang tiếp
              </button>
            </div>

            <div className="max-h-52 overflow-auto rounded-md border">
              <table className="w-full text-left text-xs">
                <thead className="sticky top-0 bg-muted">
                  <tr>
                    <th className="p-2">Bản ghi</th>
                    <th className="p-2">Quy tắc</th>
                    <th className="p-2">Trạng thái</th>
                    <th className="p-2">Thao tác</th>
                  </tr>
                </thead>

                <tbody>
                  {candidates.data?.items.map(row => (
                    <tr key={row.issue_id} className="border-t">
                      <td className="p-2">{row.record_id}</td>
                      <td className="p-2">{row.rule_id}</td>
                      <td className="p-2">{row.status}</td>
                      <td className="p-2">
                        <button
                          className={button}
                          disabled={
                            locked || contextBusy
                            || row.status !== 'PENDING_HUMAN_REVIEW'
                          }
                          onClick={() => {
                            const newId = id()
                            setContextId(newId)
                            setContextJob(null)
                            setValue('')
                            setConfirmUnit(false)
                            preview.reset()
                            prepareContext.mutate({
                              issue_id: row.issue_id,
                              context_id: newId,
                            })
                          }}
                        >
                          Chọn
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>

              {candidates.data?.items.length === 0 && (
                <p className="p-3 text-xs">Không có ứng viên.</p>
              )}
            </div>
          </>
        )}

        {contextBusy && (
          <p className="text-xs">Đang truy xuất bằng chứng...</p>
        )}

        {context.data && (
          <div className="grid gap-3 rounded-md border p-3 lg:grid-cols-2">
            <div className="space-y-2 text-sm">
              <h3 className="font-medium">{context.data.measurement}</h3>
              <p>Bronze: {String(context.data.source_context.raw_value ?? '—')}
                {' '}{String(context.data.source_context.raw_unit ?? '')}</p>
              <p>OMOP: {context.data.current_value ?? '—'}
                {' '}{context.data.current_unit}</p>

              {preview.data && (
                <div className="space-y-1 border-t pt-2">
                  {preview.data.proposal.ops.map(op => (
                    <p key={op.column} className="text-xs">
                      {op.column}: {op.old ?? '—'} → {op.new ?? '—'}
                    </p>
                  ))}
                </div>
              )}
            </div>

            <fieldset
              className="space-y-2"
              disabled={locked || preview.isPending}
            >
              {unitEdit ? (
                <select
                  className={field}
                  value={value}
                  disabled={preview.isSuccess}
                  onChange={e => setValue(e.target.value)}
                >
                  <option value="">Đơn vị chính xác</option>
                  {context.data.allowed_units.map(unit => (
                    <option key={unit.source_unit} value={unit.source_unit}>
                      {unit.source_unit}
                    </option>
                  ))}
                </select>
              ) : (
                <input
                  className={field}
                  placeholder="Giá trị đã đối chiếu"
                  value={value}
                  readOnly={preview.isSuccess}
                  onChange={e => setValue(e.target.value)}
                />
              )}

              {unitEdit && (
                <label className="flex gap-2 text-xs">
                  <input
                    type="checkbox"
                    checked={confirmUnit}
                    disabled={preview.isSuccess}
                    onChange={e => setConfirmUnit(e.target.checked)}
                  />
                  Trị số hiện tại đã đúng theo đơn vị mới
                </label>
              )}

              <input
                className={field}
                placeholder="Người duyệt"
                value={reviewer}
                readOnly={preview.isSuccess}
                onChange={e => setReviewer(e.target.value)}
              />

              <input
                className={field}
                placeholder="Mã chứng từ"
                value={sourceRef}
                readOnly={preview.isSuccess}
                onChange={e => setSourceRef(e.target.value)}
              />

              <textarea
                className={field}
                placeholder="Lý do hiệu chỉnh"
                value={reason}
                rows={2}
                readOnly={preview.isSuccess}
                onChange={e => setReason(e.target.value)}
              />

              {!preview.data ? (
                <button
                  className={button}
                  disabled={
                    !value.trim() || !reviewer.trim()
                    || sourceRef.trim().length < 3
                    || reason.trim().length < 8
                  }
                  onClick={() => preview.mutate()}
                >
                  Xem trước đề xuất
                </button>
              ) : (
                <div className="flex flex-wrap gap-2">
                  <button
                    className="rounded-md bg-primary px-3 py-2 text-xs text-primary-foreground"
                    onClick={() => decision.mutate('approved_pending_apply')}
                  >
                    Phê duyệt & thực thi
                  </button>

                  <button
                    className={button}
                    onClick={() => preview.reset()}
                  >
                    Nhập lại
                  </button>

                  <button
                    className={button}
                    onClick={() => decision.mutate('rejected')}
                  >
                    Từ chối
                  </button>
                </div>
              )}
            </fieldset>
          </div>
        )}

        {execute.isPending && (
          <p className="text-xs">Đang gửi yêu cầu thực thi...</p>
        )}

        {execute.isSuccess && (
          <p className="text-xs text-green-600">Đã gửi yêu cầu thực thi.</p>
        )}

        {decision.isSuccess && execute.isError && (
          <button className={button} onClick={() => execute.mutate()}>
            Thử gửi lại yêu cầu thực thi
          </button>
        )}
      </div>
    </details>
  )
}
