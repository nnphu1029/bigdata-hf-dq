import { z } from 'zod'
import catalog from './catalog.generated.json'
import type { ApprovalRequest } from '../../api/services/harmonization'

export const semanticSlots = catalog.slots
export const dateFormats = catalog.dateFormats
export const genderMaps = catalog.genderMaps

const slotIndex = new Map(
  semanticSlots.map(slot => [slot.slot, slot]),
)

const hexId = z.string().regex(/^[a-f0-9]{32}$/)
const sha256 = z.string().regex(/^[a-f0-9]{64}$/)

const columnSchema = z.object({
  source_column: z.string().min(1),
  semantic_slot: z.string().min(1),
  unit: z.string().nullable(),
  date_format: z.string().nullable(),
  gender_map: z.string().nullable(),
  confirmed: z.boolean(),
})

const reviewColumnSchema = columnSchema.extend({
  target_table: z.string(),
  confidence: z.number().min(0).max(1),
  margin: z.number(),
  decided_by: z.string(),
  needs_review: z.boolean(),
  conflict: z.boolean(),
  top_candidates: z.array(z.object({
    slot: z.string(),
    prob: z.number().min(0).max(1),
  })),
})

export const reviewSnapshotSchema = z.object({
  source: z.string(),
  batch_id: hexId,
  batch_proposal_id: hexId,
  manifest_sha256: sha256,
  dataset_id: z.string(),
  proposal_run_id: hexId,
  proposal_mapping_sha256: sha256,
  format: z.string(),
  total_rows: z.number().int().nonnegative(),
  column_count: z.number().int().positive(),
  needs_review: z.number().int().nonnegative(),
  conflicts: z.number().int().nonnegative(),
  status: z.literal('PENDING_REVIEW'),
  columns: z.array(reviewColumnSchema).min(1),
})

export const approvalReceiptSchema = z.object({
  source: z.string(),
  batch_id: hexId,
  approval_id: hexId,
  status: z.literal('APPROVED'),
  published: z.literal(true),
  dataset_count: z.number().int().positive(),
})

export type ReviewSnapshot = z.infer<typeof reviewSnapshotSchema>
export type ReviewColumn = z.infer<typeof columnSchema>
export type ApprovalReceipt = z.infer<typeof approvalReceiptSchema>

export function getSlot(name: string) {
  return slotIndex.get(name)
}

export function createDraft(snapshot: ReviewSnapshot): ReviewColumn[] {
  return snapshot.columns.map(column => columnSchema.parse(column))
}

export function changeSlot(
  column: ReviewColumn,
  semanticSlot: string,
): ReviewColumn {
  const slot = getSlot(semanticSlot)

  return {
    ...column,
    semantic_slot: semanticSlot,
    unit: slot?.allowedUnits.includes(column.unit ?? '')
      ? column.unit : null,
    date_format: slot?.isDate ? column.date_format : null,
    gender_map: semanticSlot === 'gender' ? column.gender_map : null,
    confirmed: false,
  }
}

export function validateReview(
  snapshot: ReviewSnapshot,
  columns: ReviewColumn[],
): string[] {
  const errors: string[] = []
  const originals = new Map(
    snapshot.columns.map(column => [column.source_column, column]),
  )

  const names = new Set<string>()
  const usedSlots = new Set<string>()

  if (
    columns.length !== snapshot.column_count ||
    columns.length !== snapshot.columns.length
  ) {
    errors.push('Review must cover every source column.')
  }

  for (const column of columns) {
    const name = column.source_column
    const original = originals.get(name)
    const slot = getSlot(column.semantic_slot)

    if (!original || names.has(name)) {
      errors.push(`${name}: invalid or duplicate source column.`)
      continue
    }

    names.add(name)

    if (!slot) {
      errors.push(`${name}: invalid semantic slot.`)
      continue
    }

    if (slot.unique && usedSlots.has(slot.slot)) {
      errors.push(`${name}: duplicate semantic slot ${slot.slot}.`)
    }

    usedSlots.add(slot.slot)

    if (slot.isMeasurement) {
      if (!slot.allowedUnits.includes(column.unit ?? '')) {
        errors.push(`${name}: select a supported measurement unit.`)
      }
    } else if (column.unit !== null) {
      errors.push(`${name}: unexpected measurement unit.`)
    }

    if (slot.isDate) {
      if (!dateFormats.includes(column.date_format ?? '')) {
        errors.push(`${name}: select a valid date format.`)
      }
    } else if (column.date_format !== null) {
      errors.push(`${name}: unexpected date format.`)
    }

    if (slot.slot === 'gender') {
      if (!genderMaps.includes(column.gender_map ?? '')) {
        errors.push(`${name}: select a valid gender encoding.`)
      }
    } else if (column.gender_map !== null) {
      errors.push(`${name}: unexpected gender encoding.`)
    }

    const changed =
      column.semantic_slot !== original.semantic_slot ||
      column.unit !== original.unit ||
      column.date_format !== original.date_format ||
      column.gender_map !== original.gender_map

    if (
      (changed || original.needs_review || original.conflict) &&
      !column.confirmed
    ) {
      errors.push(`${name}: human confirmation required.`)
    }
  }

  return errors
}

export function buildApprovalRequest(
  reviews: {
    snapshot: ReviewSnapshot
    columns: ReviewColumn[]
  }[],
  expectedDatasetIds: string[],
  reviewer: string,
  reasonCode: string,
): ApprovalRequest {
  const first = reviews[0]?.snapshot

  if (!first) throw new Error('No dataset reviews.')

  const expected = new Set(expectedDatasetIds)
  const seen = new Set<string>()

  if (reviews.length !== expected.size) {
    throw new Error('Review all datasets before approval.')
  }

  for (const { snapshot, columns } of reviews) {
    if (
      !expected.has(snapshot.dataset_id) ||
      seen.has(snapshot.dataset_id) ||
      snapshot.source !== first.source ||
      snapshot.batch_id !== first.batch_id ||
      snapshot.batch_proposal_id !== first.batch_proposal_id ||
      snapshot.manifest_sha256 !== first.manifest_sha256
    ) {
      throw new Error('Dataset review identity mismatch.')
    }

    seen.add(snapshot.dataset_id)

    const errors = validateReview(snapshot, columns)

    if (errors.length) {
      throw new Error(errors.join('\n'))
    }
  }

  if (
    !/^[\p{L}\p{N}][\p{L}\p{N}\p{M} ._:@-]{0,127}$/u.test(reviewer.trim()) || /[^\p{L}\p{N}\p{M} ._:@-]/u.test(reviewer) ||
    ![
      'MAPPING_CONFIRMED',
      'MAPPING_CORRECTED',
      'REVIEW_RESOLVED',
    ].includes(reasonCode.trim())
  ) {
    throw new Error('Valid reviewer and reason are required.')
  }

  return {
    reviewer: reviewer.trim(),
    reason_code: reasonCode.trim(),
    review: {
      source: first.source,
      batch_id: first.batch_id,
      batch_proposal_id: first.batch_proposal_id,
      manifest_sha256: first.manifest_sha256,
      datasets: reviews.map(({ snapshot, columns }) => ({
        source: snapshot.source,
        batch_id: snapshot.batch_id,
        batch_proposal_id: snapshot.batch_proposal_id,
        dataset_id: snapshot.dataset_id,
        proposal_run_id: snapshot.proposal_run_id,
        proposal_mapping_sha256: snapshot.proposal_mapping_sha256,
        columns: columns.map(column => columnSchema.parse(column)),
      })),
    },
  }
}
