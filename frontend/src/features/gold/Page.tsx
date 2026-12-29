import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { PipelineWorkspace } from '@/shared/components/PipelineWorkspace'
import { LiveTaskProgress } from '@/shared/components/LiveTaskProgress'
import { useActiveBatch } from '@/shared/hooks/use-active-batch'
import { useCurrentDQRevision } from '@/api/hooks/use-data-quality'
import {
  GOLD_DAG,
  assessGold,
  approveGold,
  executeGold,
  getGoldAssessment,
  getGoldRun,
  getGoldRelease,
  getGoldManifest,
  getGoldHistory,
  getGoldRecovery,
  canApproveGold,
  type GoldSubmission,
} from '@/api/services/gold'

const buttonClass =
  'rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground disabled:opacity-50'

const inputClass =
  'w-full rounded-md border bg-background px-3 py-2 text-sm'

const sectionClass = 'space-y-4 rounded-lg border bg-card p-5'

export function GoldWorkspace({ source, batchId }: {
  source: string
  batchId: string
}) {
  const [threshold, setThreshold] = useState('90')
  const [allowPartial, setAllowPartial] = useState(false)
  const [reviewer, setReviewer] = useState('')
  const [reason, setReason] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const [acceptPartial, setAcceptPartial] = useState(false)
  const [job, setJob] = useState<GoldSubmission | null>(null)
  const [assessmentId, setAssessmentId] = useState('')
  const [releaseId, setReleaseId] = useState('')
  const [offset, setOffset] = useState(0)

  const currentDQ = useCurrentDQRevision(
    source, batchId, Boolean(source && batchId),
  )

  const verifiedDQRunId =
    currentDQ.isSuccess
    && !currentDQ.isError
    && !currentDQ.isFetching
    && currentDQ.data.status === 'VERIFIED'
      ? currentDQ.data.dq_run_id
      : null

  const keys = useRef(new Map<string, string>())

  function requestKey(body: unknown) {
    const fingerprint = JSON.stringify(body)
    let key = keys.current.get(fingerprint)

    if (!key) {
      key = crypto.randomUUID()
      keys.current.set(fingerprint, key)
    }

    return key
  }

  const recovered = useRef(false)
  const restoredConfig = useRef(false)
  const recoveredJob = useRef(false)

  const recovery = useQuery({
    queryKey: ['gold', 'recovery', source, batchId],
    queryFn: ({ signal }) =>
      getGoldRecovery(source, batchId, signal),
    staleTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  })

  const recoveryReady = Boolean(
    recovery.isSuccess
    && !recovery.isFetching
    && recovery.data.complete
    && recovery.data.active.length <= 1,
  )

  useEffect(() => {
    if (
      recovered.current
      || !recoveryReady
      || !recovery.data
    ) return

    recovered.current = true

    const result = recovery.data
    const active = result.active[0]

    const recoveredAssessmentId =
      active?.assessment_id
      ?? result.latest_assessment?.assessment_id

    const recoveredReleaseId =
      active?.release_id
      ?? result.latest_release?.release_id

    if (recoveredAssessmentId) {
      setAssessmentId(recoveredAssessmentId)
    }

    if (recoveredReleaseId) {
      setReleaseId(recoveredReleaseId)
    }

    if (active) {
      recoveredJob.current = true
      setJob(active)
    }
  }, [recoveryReady, recovery.data])

  const status = useQuery({
    queryKey: ['gold', 'run', job?.run_id],
    queryFn: ({ signal }) => getGoldRun(job!.run_id, signal),
    enabled: Boolean(job),
    retry: false,
    refetchInterval: q => {
      const state = q.state.data?.state
      if (state === 'success' || state === 'failed') return false
      return q.state.status === 'error' ? 30000 : 5000
    },
    refetchIntervalInBackground: false,
  })

  const state = status.data?.state
  const terminal = state === 'success' || state === 'failed'
  const busy = Boolean(job && !terminal)

  const assessment = useQuery({
    queryKey: ['gold', 'assessment', source, batchId, assessmentId],
    queryFn: ({ signal }) =>
      getGoldAssessment(source, batchId, assessmentId, signal),
    enabled: Boolean(assessmentId)
      && (job?.mode !== 'assess' || state === 'success'),
    retry: false,
    staleTime: 300000,
  })

  useEffect(() => {
    if (
      restoredConfig.current
      || !assessment.isSuccess
      || !assessment.data
    ) return

    restoredConfig.current = true

    const a = assessment.data.assessment

    setThreshold(String(a.threshold))
    setAllowPartial(a.allow_partial)
    setConfirmed(false)
    setAcceptPartial(false)
  }, [assessment.isSuccess, assessment.data])

  const history = useQuery({
    queryKey: ['gold', 'history', source, batchId, offset, job?.run_id, state],
    queryFn: ({ signal }) =>
      getGoldHistory(source, batchId, offset, signal),
    retry: false,
    staleTime: 15000,
    refetchOnWindowFocus: true,
  })

  const release = useQuery({
    queryKey: ['gold', 'release', source, batchId, releaseId, job?.run_id, state],
    queryFn: async ({ signal }) => {
      const result = await getGoldRelease(releaseId, signal)
      if (result.source !== source || result.batch_id !== batchId) {
        throw new Error('Gold release batch mismatch')
      }
      return result
    },
    enabled: Boolean(releaseId)
      && (job?.mode !== 'approve' || terminal),
    retry: false,
    refetchInterval: q =>
      busy && job?.mode === 'execute'
        ? q.state.status === 'error' ? 30000 : 10000
        : false,
    refetchIntervalInBackground: false,
  })

  const manifest = useQuery({
    queryKey: ['gold', 'manifest', releaseId, release.data?.manifest_sha256],
    queryFn: ({ signal }) => getGoldManifest(release.data!, signal),
    enabled: release.data?.status === 'PUBLISHED',
    retry: false,
    staleTime: 300000,
  })

  const submit = useMutation({
    mutationFn: async (mode: 'assess' | 'approve' | 'execute') => {
      if (mode === 'assess') {
        if (!verifiedDQRunId) {
          throw new Error('Verified DQ revision unavailable')
        }

        return assessGold(
          source, batchId, Number(threshold), allowPartial,
          requestKey([
            mode, source, batchId, threshold,
            allowPartial, verifiedDQRunId,
          ]),
        )
      }

      if (mode === 'approve' && assessment.data) {
        if (
          !verifiedDQRunId
          || assessment.data.assessment.dq_run_id !== verifiedDQRunId
          || assessment.data.assessment.threshold !== Number(threshold)
          || assessment.data.assessment.allow_partial !== allowPartial
        ) {
          throw new Error('Gold assessment is stale. Reassessment required.')
        }

        return approveGold(
          assessment.data, reviewer, reason, confirmed, acceptPartial,
          requestKey([
            mode, assessmentId, reviewer, reason,
            confirmed, acceptPartial,
          ]),
        )
      }

      if (mode === 'execute' && release.data?.status === 'PLANNED') {
        if (
          !verifiedDQRunId
          || release.data.dq_run_id !== verifiedDQRunId
        ) {
          throw new Error('Gold release DQ revision mismatch')
        }

        return executeGold(
          releaseId,
          `v9_gold_execute_${releaseId}`,
        )
      }

      throw new Error('Gold action unavailable')
    },
    onSuccess: result => {
      recoveredJob.current = false
      restoredConfig.current = true
      setJob(result)

      if (result.mode === 'assess') {
        setAssessmentId(result.assessment_id!)
        setConfirmed(false)
        setAcceptPartial(false)
      }

      if (result.mode === 'approve') {
        setReleaseId(result.release_id!)
      }
    },
  })

  const dispatched = useRef(new Set<string>())

  useEffect(() => {
    if (
      recoveredJob.current
      || job?.mode !== 'approve'
      || state !== 'success'
      || status.isError
      || release.isError
      || release.isFetching
      || release.data?.status !== 'PLANNED'
      || release.data.release_id !== job.release_id
      || release.data.release_id !== releaseId
      || submit.isPending
      || submit.isError
      || dispatched.current.has(releaseId)
    ) return

    dispatched.current.add(releaseId)
    submit.mutate('execute')
  }, [
    job, state, status.isError,
    release.data, release.isError, release.isFetching,
    releaseId, submit,
  ])

  const a = assessment.data?.assessment

  const assessmentCurrent = Boolean(
    a && verifiedDQRunId
    && a.dq_run_id === verifiedDQRunId
    && a.threshold === Number(threshold)
    && a.allow_partial === allowPartial,
  )

  const locked = !recoveryReady
    || busy || submit.isPending
    || submit.isError || status.isError
    || history.isError || history.isFetching

  const validThreshold =
    threshold.trim() !== ''
    && Number.isInteger(Number(threshold))
    && Number(threshold) >= 1
    && Number(threshold) <= 100

  const existingRelease = history.data?.releases.some(
    item => item.status !== 'FAILED',
  )

  const canAssess = !locked && validThreshold
    && Boolean(verifiedDQRunId)
    && history.isSuccess && offset === 0 && !existingRelease

  const canApprove = !locked
    && assessmentCurrent
    && history.isSuccess && offset === 0 && !existingRelease
    && Boolean(assessment.data && canApproveGold(assessment.data))
    && confirmed
    && reviewer.trim().length > 0
    && reviewer.trim().length <= 128
    && reason.trim().length >= 8
    && reason.trim().length <= 2000
    && (!a?.partial || acceptPartial)

  const canExecute = !locked
    && Boolean(verifiedDQRunId)
    && release.data?.dq_run_id === verifiedDQRunId
    && release.data?.status === 'PLANNED'
    && !release.isError
    && !release.isFetching
    && !(job?.mode === 'execute' && state === 'failed')

  return (
    <div className="space-y-4">
      {!recoveryReady && (
        <section
          role="status"
          className="rounded-md border bg-card px-3 py-2 text-xs"
        >
          {recovery.isError
            ? 'Không thể khôi phục trạng thái Gold.'
            : recovery.data && !recovery.data.complete
              ? 'Lịch sử Gold chưa đầy đủ. Tạm khóa thao tác.'
              : (recovery.data?.active.length ?? 0) > 1
                ? 'Phát hiện nhiều Gold run. Cần đối soát.'
                : 'Đang khôi phục trạng thái Gold.'}

          {!recovery.isFetching && (
            <button
              className="ml-3 text-primary underline"
              onClick={() => void recovery.refetch()}
            >
              Kiểm tra lại
            </button>
          )}
        </section>
      )}

      {job && (
        <section className={sectionClass}>
          <div className="flex justify-between gap-3">
            <h2 className="font-semibold">Tiến độ Gold</h2>
            <span className="text-sm">{state ?? job.state}</span>
          </div>

          <p className="break-all font-mono text-xs text-muted-foreground">
            {job.run_id}
          </p>

          <LiveTaskProgress
            dagId={GOLD_DAG}
            runId={job.run_id}
            active={busy}
          />

          {state === 'failed' && (
            <p role="alert" className="text-sm text-red-600">
              Pipeline thất bại. Kiểm tra log Airflow trước khi thực hiện lại.
            </p>
          )}

          {status.isError && (
            <button
              className={buttonClass}
              onClick={() => void status.refetch()}
            >
              Kiểm tra lại trạng thái
            </button>
          )}
        </section>
      )}

      {submit.isError && (
        <section role="alert" className={sectionClass}>
          <p className="text-sm text-red-600">{submit.error.message}</p>
          <p className="text-sm text-muted-foreground">
            Không gửi yêu cầu mới khi chưa xác định kết quả yêu cầu trước.
          </p>
          <button
            className={buttonClass}
            disabled={submit.isPending}
            onClick={() => {
              if (submit.variables) submit.mutate(submit.variables)
            }}
          >
            Kiểm tra lại yêu cầu
          </button>
        </section>
      )}

      {(
        <section className={sectionClass}>
          <h2 className="font-semibold">Cấu hình Gold Gate</h2>

          {!verifiedDQRunId && (
            <p role="status" className="text-xs text-amber-600">
              {currentDQ.isError
                ? 'Không thể xác minh DQ revision.'
                : currentDQ.data?.status === 'TRANSITIONING'
                  ? 'DQ đang được cập nhật. Vui lòng chờ.'
                  : 'Đang kiểm tra DQ revision đã xác minh.'}
            </p>
          )}

          {a && verifiedDQRunId && !assessmentCurrent && (
            <p role="alert" className="text-xs text-amber-600">
              Kết quả đánh giá không còn phù hợp với DQ revision
              hoặc cấu hình hiện tại. Cần đánh giá lại.
            </p>
          )}

          <label className="block space-y-2 text-sm">
            <span>Ngưỡng bệnh nhân đủ điều kiện (%)</span>
            <input
              className={inputClass}
              type="number"
              min={1}
              max={100}
              step={1}
              value={threshold}
              disabled={locked}
              onChange={e => setThreshold(e.target.value)}
            />
          </label>

          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={allowPartial}
              disabled={locked}
              onChange={e => setAllowPartial(e.target.checked)}
            />
            Cho phép đánh giá Partial Silver
          </label>

          <button
            className={buttonClass}
            disabled={!canAssess}
            onClick={() => submit.mutate('assess')}
          >
            Đánh giá điều kiện Gold
          </button>

          {existingRelease && (
            <p className="text-sm text-amber-600">
              Batch đã có release. Xem lịch sử công bố.
            </p>
          )}

          {assessment.isError && (
            <p role="alert" className="text-sm text-red-600">
              Không thể xác minh kết quả đánh giá.
            </p>
          )}

          {a && (
            <>
              <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                {[
                  ['Tổng bệnh nhân', a.total_people],
                  ['Đủ điều kiện', a.eligible_people],
                  ['Bị loại', a.excluded_people],
                  ['Tỷ lệ đủ điều kiện', `${a.percent.toFixed(2)}%`],
                ].map(([label, value]) => (
                  <div key={label} className="rounded-md border p-4">
                    <p className="text-xs text-muted-foreground">{label}</p>
                    <p className="mt-1 text-2xl font-semibold">{value}</p>
                  </div>
                ))}
              </div>

              <div className="h-2 overflow-hidden rounded-full bg-muted">
                <div
                  className="h-full rounded-full bg-teal-600"
                  style={{ width: `${a.percent}%` }}
                />
              </div>

              <p className="text-sm">
                Ngưỡng đánh giá: {a.threshold}% ·
                {' '}{a.passed ? 'Đạt ngưỡng' : 'Không đạt ngưỡng'}
              </p>

              <p className="break-all text-xs text-muted-foreground">
                DQ run: {a.dq_run_id}
              </p>


            </>
          )}
        </section>
      )}

      {a && (
        <section className={sectionClass}>
          <h2 className="font-semibold">Xác nhận và công bố Gold</h2>

          {!a ? (
            <p className="text-sm">Cần hoàn thành đánh giá Gold trước.</p>
          ) : (
            <>
              <p className={
                a.release_ready ? 'text-emerald-600' : 'text-amber-600'
              }>
                {a.release_ready
                  ? 'Đủ điều kiện xem xét công bố'
                  : 'Chưa đủ điều kiện công bố'}
              </p>

              <div className="space-y-1 text-sm">
                <p>Bệnh nhân đủ điều kiện: {a.eligible_people}/{a.total_people}</p>
                <p>Ngưỡng đã đánh giá: {a.threshold}%</p>
                <p>Lỗi cấp quần thể: {a.population_errors}</p>
                <p>Đề xuất chưa xử lý: {a.pending_edits ?? '—'}</p>
                <p>Trạng thái review: {a.review_status}</p>
              </div>

              {a.release_blockers.map(blocker => (
                <p key={blocker} className="rounded-md border p-3 text-sm text-amber-600">
                  {blocker}
                </p>
              ))}

              {release.data?.status !== 'PUBLISHED'
                && !history.data?.releases.some(
                  item => item.status === 'PUBLISHED',
                ) && (
                <>
              <fieldset disabled={
                locked || !assessmentCurrent
                || !a.release_ready || Boolean(existingRelease)
              }
                className="space-y-3 disabled:opacity-60">
                <label className="block space-y-1 text-sm">
                  Người kiểm duyệt
                  <input
                    className={inputClass}
                    value={reviewer}
                    maxLength={128}
                    onChange={e => setReviewer(e.target.value)}
                  />
                </label>

                <label className="block space-y-1 text-sm">
                  Lý do công bố
                  <textarea
                    className={inputClass}
                    rows={3}
                    maxLength={2000}
                    value={reason}
                    onChange={e => setReason(e.target.value)}
                  />
                </label>

                {a.partial && (
                  <label className="flex gap-2 text-sm">
                    <input
                      type="checkbox"
                      checked={acceptPartial}
                      onChange={e => setAcceptPartial(e.target.checked)}
                    />
                    Chấp thuận công bố từ Partial Silver
                  </label>
                )}

                <label className="flex gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={confirmed}
                    onChange={e => setConfirmed(e.target.checked)}
                  />
                  Xác nhận số bệnh nhân và ngưỡng đã đánh giá
                </label>
              </fieldset>

              <button
                className={buttonClass}
                disabled={!canApprove}
                onClick={() => submit.mutate('approve')}
              >
                Xác nhận và công bố Gold
              </button>
                </>
              )}
            </>
          )}
        </section>
      )}

      {Boolean(releaseId) && (
        <section className={sectionClass}>
          <h2 className="font-semibold">Kết quả công bố</h2>

          {!releaseId && (
            <p className="text-sm">Chưa chọn release Gold.</p>
          )}

          {release.data && (
            <div className="space-y-2 text-sm">
              <p className="break-all font-mono text-xs">
                {release.data.release_id}
              </p>
              <p>Trạng thái: {release.data.status}</p>
              <p>Số bệnh nhân: {release.data.person_count}</p>
              <p>Ngưỡng: {release.data.threshold}%</p>
              <p>Người duyệt: {release.data.reviewer}</p>
            </div>
          )}

          {release.isError && (
            <p role="alert" className="text-sm text-red-600">
              Không thể xác minh release.
            </p>
          )}

          {release.data?.status === 'PLANNED'
            && (
              job?.mode !== 'approve'
              || (recoveredJob.current && state === 'success')
            ) && (
            <button
              className={buttonClass}
              disabled={!canExecute}
              onClick={() => submit.mutate('execute')}
            >
              Tiếp tục công bố đã được phê duyệt
            </button>
          )}

          {!recoveredJob.current
            && job?.mode === 'approve' && state === 'success'
            && release.data?.status === 'PLANNED' && (
            <p className="text-sm text-muted-foreground">
              Đã phê duyệt. Đang chuyển sang công bố Gold.
            </p>
          )}

          {manifest.data && !manifest.isError && (
            <div className="space-y-2 rounded-md border p-4">
              <p className="font-medium text-emerald-600">
                Gold đã công bố và xác minh manifest
              </p>
              <p className="text-sm">
                Bệnh nhân đã công bố: {manifest.data.eligible_people}
              </p>
              <p className="break-all font-mono text-xs">
                SHA256: {release.data?.manifest_sha256}
              </p>
            </div>
          )}

          {manifest.isError && (
            <p role="alert" className="text-sm text-red-600">
              Xác minh Gold manifest thất bại.
            </p>
          )}
        </section>
      )}

      {(
        <section className={sectionClass}>
          <h2 className="font-semibold">Lịch sử công bố</h2>

          {history.isError && (
            <p role="alert" className="text-sm text-red-600">
              Không thể tải lịch sử Gold.
            </p>
          )}

          {history.isSuccess && !history.data.releases.length && (
            <p className="text-sm text-muted-foreground">
              Chưa có release Gold.
            </p>
          )}

          {history.data?.releases.map(item => (
            <button
              key={item.release_id}
              disabled={locked}
              className="flex w-full flex-wrap items-center justify-between gap-3 rounded-md border p-3 text-left text-sm hover:bg-muted disabled:opacity-50"
              onClick={() => {
                setReleaseId(item.release_id)
              }}
            >
              <code>{item.release_id.slice(0, 12)}</code>
              <span>{item.person_count} bệnh nhân</span>
              <span>{item.status}</span>
              <span>{item.created_at ?? '—'}</span>
            </button>
          ))}

          <div className="flex gap-2">
            <button
              className={buttonClass}
              disabled={offset === 0 || locked}
              onClick={() => setOffset(v => Math.max(0, v - 50))}
            >
              Trang trước
            </button>

            <button
              className={buttonClass}
              disabled={!history.data?.has_more || locked}
              onClick={() => setOffset(v => v + 50)}
            >
              Trang sau
            </button>
          </div>
        </section>
      )}
    </div>
  )
}

export default function Page() {
  const { activeBatch } = useActiveBatch()

  return (
    <PipelineWorkspace
      title="Gold Registry"
      description="B5 · Quality gate and governed publication."
    >
      {activeBatch && (
        <GoldWorkspace
          key={`${activeBatch.source}:${activeBatch.batchId}`}
          source={activeBatch.source}
          batchId={activeBatch.batchId}
        />
      )}
    </PipelineWorkspace>
  )
}
