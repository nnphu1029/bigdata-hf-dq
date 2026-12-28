import { useTranslation } from 'react-i18next'
import { useState } from 'react'
import { AlertTriangle, CheckCircle2 } from 'lucide-react'
import {
  semanticSlots,
  dateFormats,
  genderMaps,
  getSlot,
  changeSlot,
  validateReview,
  type ReviewSnapshot,
  type ReviewColumn,
} from './review'

interface Props {
  snapshot: ReviewSnapshot
  columns: ReviewColumn[]
  onChange: (columns: ReviewColumn[]) => void
  disabled?: boolean
}

const fieldClass =
  'h-9 w-full rounded-md border bg-background px-2 text-xs'

export function MappingReviewEditor({
  snapshot,
  columns,
  onChange,
  disabled = false,
}: Props) {
  const { t } = useTranslation()
  const [reviewOnly, setReviewOnly] = useState(false)

  const errors = validateReview(snapshot, columns)

  const confirmed = columns.filter(
    column => column.confirmed,
  ).length

  function update(
    index: number,
    patch: Partial<ReviewColumn>,
  ) {
    onChange(columns.map((column, i) =>
      i === index ? { ...column, ...patch } : column,
    ))
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="font-semibold">{t("Mapping review")}</h3>
          <p className="mt-1 text-xs text-muted-foreground">
            {t('{{done}}/{{total}} columns explicitly confirmed', { done: confirmed, total: columns.length })}
          </p>
        </div>

        <span className={`flex items-center gap-2 text-sm ${
          errors.length ? 'text-warning' : 'text-success'
        }`}>
          {errors.length
            ? <AlertTriangle size={16} />
            : <CheckCircle2 size={16} />}
          {errors.length
            ? t('{{count}} validation issues', { count: errors.length })
            : t("Local validation passed")}
        </span>
      </div>

      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={reviewOnly}
          onChange={e => setReviewOnly(e.target.checked)}
        />
        {t("Show columns flagged by the original proposal")}
      </label>

      <fieldset disabled={disabled} className="min-w-0">
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full min-w-[950px] text-left text-sm">
            <thead className="bg-muted text-muted-foreground">
              <tr>
                {[
                  'Source column',
                  'Semantic slot',
                  'Transformation',
                  'Proposal evidence',
                  'Confirm',
                ].map(label => (
                  <th key={t(String(label))} className="p-3 font-medium">
                    {t(String(label))}
                  </th>
                ))}
              </tr>
            </thead>

            <tbody className="divide-y">
              {columns.map((column, index) => {
                const original = snapshot.columns.find(
                  item => item.source_column === column.source_column,
                )

                if (!original) return null

                if (
                  reviewOnly &&
                  !original.needs_review &&
                  !original.conflict
                ) return null

                const slot = getSlot(column.semantic_slot)

                return (
                  <tr key={column.source_column}>
                    <td className="p-3 align-top">
                      <p className="font-mono text-xs">
                        {column.source_column}
                      </p>

                      {original.conflict ? (
                        <p className="mt-2 text-xs text-error">
                          {t("Original conflict")}
                        </p>
                      ) : original.needs_review ? (
                        <p className="mt-2 text-xs text-warning">
                          {t("Needs review")}
                        </p>
                      ) : null}
                    </td>

                    <td className="min-w-56 p-3 align-top">
                      <select
                        aria-label={t('Slot for {{column}}', { column: column.source_column })}
                        className={fieldClass}
                        value={column.semantic_slot}
                        onChange={e => update(
                          index,
                          changeSlot(column, e.target.value),
                        )}
                      >
                        {semanticSlots.map(item => (
                          <option key={item.slot} value={item.slot}>
                            {item.slot}
                          </option>
                        ))}
                      </select>

                      <p className="mt-2 text-xs text-muted-foreground">
                        {slot?.targetTable}
                      </p>

                      <p className="mt-1 text-xs text-muted-foreground">
                        {slot?.description}
                      </p>
                    </td>

                    <td className="min-w-40 p-3 align-top">
                      {slot?.isMeasurement ? (
                        <select
                          aria-label={t('Unit for {{column}}', { column: column.source_column })}
                          className={fieldClass}
                          value={column.unit ?? ''}
                          onChange={e => update(index, {
                            unit: e.target.value || null,
                            confirmed: false,
                          })}
                        >
                          <option value="">{t("Select unit")}</option>
                          {slot.allowedUnits.map(unit => (
                            <option key={unit}>{unit}</option>
                          ))}
                        </select>
                      ) : slot?.isDate ? (
                        <select
                          aria-label={t('Date format for {{column}}', { column: column.source_column })}
                          className={fieldClass}
                          value={column.date_format ?? ''}
                          onChange={e => update(index, {
                            date_format: e.target.value || null,
                            confirmed: false,
                          })}
                        >
                          <option value="">{t("Select format")}</option>
                          {dateFormats.map(format => (
                            <option key={format}>{format}</option>
                          ))}
                        </select>
                      ) : column.semantic_slot === 'gender' ? (
                        <select
                          aria-label={t('Gender encoding for {{column}}', { column: column.source_column })}
                          className={fieldClass}
                          value={column.gender_map ?? ''}
                          onChange={e => update(index, {
                            gender_map: e.target.value || null,
                            confirmed: false,
                          })}
                        >
                          <option value="">{t("Select encoding")}</option>
                          {genderMaps.map(map => (
                            <option key={map}>{map}</option>
                          ))}
                        </select>
                      ) : (
                        <span className="text-xs text-muted-foreground">
                          {t("Not applicable")}
                        </span>
                      )}
                    </td>

                    <td className="min-w-48 space-y-2 p-3 align-top">
                      <p className="text-xs">
                        {t("Confidence:")} {(original.confidence * 100).toFixed(1)}%
                      </p>

                      <progress
                        aria-label={t('Original confidence for {{column}}', { column: column.source_column })}
                        className="h-2 w-full accent-primary"
                        max={1}
                        value={original.confidence}
                      />

                      <p className="text-xs text-muted-foreground">
                        {original.decided_by}
                      </p>

                      {original.top_candidates.slice(0, 3).map(candidate => (
                        <button
                          key={candidate.slot}
                          type="button"
                          onClick={() => update(
                            index,
                            changeSlot(column, candidate.slot),
                          )}
                          className="block text-left text-xs text-primary hover:underline"
                        >
                          {candidate.slot} · {(candidate.prob * 100).toFixed(1)}%
                        </button>
                      ))}
                    </td>

                    <td className="p-3 text-center align-top">
                      <input
                        type="checkbox"
                        aria-label={t('Confirm {{column}}', { column: column.source_column })}
                        checked={column.confirmed}
                        onChange={e => update(index, {
                          confirmed: e.target.checked,
                        })}
                        className="size-4 accent-primary"
                      />
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </fieldset>

      {errors.length > 0 && (
        <div className="rounded-md border bg-warning/5 p-4">
          <h4 className="text-sm font-medium text-warning">
            {t("Validation issues")}
          </h4>

          <ul className="mt-2 max-h-40 space-y-1 overflow-y-auto text-xs">
            {errors.map((error, index) => (
              <li key={index}>{t(error)}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}
