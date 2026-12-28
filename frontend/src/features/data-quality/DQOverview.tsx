import { useTranslation } from 'react-i18next'
import type { DQManifest } from '@/api/services/data-quality'
import { formatNumber } from '@/shared/utils/format'

export function DQOverview({ manifest }: {
  manifest: DQManifest
}) {
  const { t, i18n } = useTranslation()
  const s = manifest.summary

  const metrics = [
    ['DQ Score', new Intl.NumberFormat(
      i18n.resolvedLanguage === 'vi' ? 'vi-VN' : 'en-US',
      { maximumFractionDigits: 2 },
    ).format(s.dq_score_pct) + '%'],
    ['Total findings', formatNumber(s.total_issues)],
    ['Affected records', formatNumber(s.affected_records)],
    ['Affected patients', formatNumber(s.affected_people)],
  ]

  const detectors = [
    ['Rule-based', 'rule_issues'],
    ['IQR', 'iqr_issues'],
    ['PSI', 'psi_issues'],
    ['Isolation Forest', 'if_issues'],
  ]

  return (
    <div className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {metrics.map(([label, value]) => (
          <div key={label} className="rounded-lg border bg-card p-5">
            <p className="text-sm text-muted-foreground">{t(label)}</p>
            <p className="mt-2 text-3xl font-semibold tabular-nums">
              {value}
            </p>
          </div>
        ))}
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <section className="rounded-lg border bg-card p-5">
          <h2 className="font-semibold">{t('Patient quality')}</h2>

          <div className="my-4 flex h-4 overflow-hidden rounded-full bg-muted">
            <div
              className="bg-emerald-600"
              style={{ width: `${s.dq_score_pct}%` }}
            />
            <div
              className="bg-amber-500"
              style={{
                width: `${s.total_people ? 100 - s.dq_score_pct : 0}%`,
              }}
            />
          </div>

          {[
            ['Total patients', s.total_people],
            ['Clean patients', s.clean_people],
            ['Affected patients', s.affected_people],
            ['Total records', s.total_records],
            ['Open findings', s.open_issues],
            ['Finding groups', s.issue_groups],
            ['Population findings', s.population_issues],
          ].map(([label, value]) => (
            <div key={label} className="flex justify-between border-b py-2 text-sm">
              <span>{t(String(label))}</span>
              <span className="font-medium tabular-nums">
                {formatNumber(Number(value))}
              </span>
            </div>
          ))}

          <p className="mt-3 text-xs text-muted-foreground">
            {t('DQ score measures clean patients, not Gold eligibility.')}
          </p>
        </section>

        <section className="rounded-lg border bg-card p-5">
          <h2 className="font-semibold">{t('Detector results')}</h2>

          <div className="mt-4 space-y-5">
            {detectors.map(([label, artifact]) => {
              const n = manifest.artifacts[artifact]?.rows

              return (
                <div key={artifact}>
                  <div className="mb-2 flex justify-between text-sm">
                    <span>{t(label)}</span>
                    <span className="font-medium">
                      {formatNumber(n)}
                    </span>
                  </div>
                  <div className="h-2 overflow-hidden rounded-full bg-muted">
                    <div
                      className="h-full rounded-full bg-teal-600"
                      style={{
                        width: `${s.total_issues && n !== undefined
                          ? Math.min(100, n / s.total_issues * 100)
                          : 0}%`,
                      }}
                    />
                  </div>
                </div>
              )
            })}
          </div>

          <div className="mt-6 border-t pt-4 text-sm">
            <p>{t('Validation checks')}: {manifest.validation_checks}</p>
            <p>{t('Delta artifacts')}: {Object.keys(manifest.artifacts).length}</p>
            <p>{t('ML models')}: {Object.keys(manifest.models).length}</p>
            <p>{t('Quarantined records')}: {s.record_quarantine_count}</p>
          </div>
        </section>
      </div>
    </div>
  )
}
