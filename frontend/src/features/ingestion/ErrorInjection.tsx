import { useTranslation } from 'react-i18next'

export const defaultRates: Record<string, number> = {
  "missing": 2.0,
  "range": 1.0,
  "unit": 1.5,
  "temporal": 1.0,
  "coding": 1.0,
  "outlier": 1.0,
  "duplicate": 1.0
}

const labels: Record<string, string> = {
  missing: 'Missing data',
  range: 'Invalid range',
  unit: 'Invalid unit',
  temporal: 'Temporal error',
  coding: 'Invalid coding',
  outlier: 'Outlier',
  duplicate: 'Duplicate records',
}

interface Props {
  rates: Record<string, number>
  onChange: (rates: Record<string, number>) => void
  records: number
}

export function ErrorInjection({
  rates,
  onChange,
  records,
}: Props) {
  const { t } = useTranslation()

  const total = Object.values(rates)
    .reduce((sum, value) => sum + value, 0)

  const invalid = Object.values(rates).some(
    value => !Number.isFinite(value)
      || value < 0 || value > 100,
  ) || total > 100 + 1e-7

  const count = (rate: number) =>
    Number.isFinite(records) && Number.isFinite(rate)
      ? Math.max(0, Math.floor(records * rate / 100))
      : 0

  const estimated = Object.values(rates)
    .reduce((sum, rate) => sum + count(rate), 0)

  return (
    <section className="space-y-4 rounded-lg border p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">
          {t('Error injection')}
        </h3>

        <div className="flex gap-2">
          <button
            type="button"
            className="rounded-md border px-3 py-1.5 text-xs hover:bg-muted"
            onClick={() => onChange({ ...defaultRates })}
          >
            {t('Reset defaults')}
          </button>

          <button
            type="button"
            className="rounded-md border px-3 py-1.5 text-xs hover:bg-muted"
            onClick={() => onChange(
              Object.fromEntries(
                Object.keys(defaultRates).map(key => [key, 0]),
              ),
            )}
          >
            {t('No errors')}
          </button>
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        {Object.keys(defaultRates).map(key => (
          <label
            key={key}
            className="rounded-md border bg-background p-3"
          >
            <span className="text-sm font-medium">
              {t(labels[key] ?? key)}
            </span>

            <div className="mt-2 flex items-center gap-2">
              <input
                type="number"
                min={0}
                max={100}
                step={0.1}
                value={Number.isFinite(rates[key])
                  ? rates[key] : ''}
                onChange={e => onChange({
                  ...rates,
                  [key]: e.target.valueAsNumber,
                })}
                className="h-9 min-w-0 flex-1 rounded-md border bg-background px-3 text-sm"
              />
              <span className="text-sm text-muted-foreground">
                %
              </span>
            </div>

            <p className="mt-2 text-xs text-muted-foreground">
              {t('Estimated errors')}: {count(rates[key]).toLocaleString()}
            </p>
          </label>
        ))}
      </div>

      <div className="grid grid-cols-2 gap-3 border-t pt-3 text-sm">
        <div>
          <p className="text-muted-foreground">
            {t('Total error rate')}
          </p>
          <p className="mt-1 font-semibold">
            {Number.isFinite(total) ? total.toFixed(2) : '—'}%
          </p>
        </div>

        <div>
          <p className="text-muted-foreground">
            {t('Estimated errors')}
          </p>
          <p className="mt-1 font-semibold">
            {estimated.toLocaleString()}
          </p>
        </div>
      </div>

      {invalid && (
        <p role="alert" className="text-xs text-error">
          {t('Invalid error rates')}
        </p>
      )}

      <p className="text-xs text-muted-foreground">
        {t('Error rates are based on original records. Actual counts may vary.')}
      </p>
    </section>
  )
}
