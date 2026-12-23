import type { PackagingType } from '@/types/inventory'

export const PACKAGING_TYPE_LABEL: Record<PackagingType, string> = {
  BAL: 'Bal (BAL)',
  KTK: 'Kotak (KTK)',
  PCS: 'Pcs (PCS)',
}

/** Display order; the first type still free for a kemasan is the default on new sales lines. */
export const PACKAGING_TYPES: readonly PackagingType[] = ['KTK', 'BAL', 'PCS']
