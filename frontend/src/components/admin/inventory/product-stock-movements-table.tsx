import { useMemo, useState } from 'react'
import {
  flexRender,
  getCoreRowModel,
  useReactTable,
  type ColumnDef,
} from '@tanstack/react-table'
import { ChevronLeft, ChevronRight, Search } from 'lucide-react'
import { Link } from 'react-router-dom'

import { StockMovementNote } from '@/components/admin/inventory/stock-movement-note'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { DateRangePickerInput } from '@/components/ui/date-range-picker-input'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { useProductStockMovementsQuery } from '@/hooks/use-inventory-query'
import { useDebouncedSearch } from '@/hooks/use-debounced-search'
import { useTableSorting } from '@/hooks/use-table-sorting'
import { createOrderingChangeHandler } from '@/lib/table-sorting'
import { packagingLabelWithMass } from '@/lib/format-packaging-mass'
import { formatProductMassKgFromGrams } from '@/lib/format-product-mass'
import { cn } from '@/lib/utils'
import type { ProductStockMovement, ProductStockMovementListParams, StockMovementType } from '@/types/inventory'
import { DEFAULT_TABLE_PAGE_SIZE, TABLE_PAGE_SIZES } from '@/constants/table-pagination'

const PAGE_SIZES = TABLE_PAGE_SIZES

function fmtDt(iso: string) {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('id-ID', {
    dateStyle: 'short',
    timeStyle: 'short',
  })
}

function fmtDate(iso: string) {
  return new Date(iso).toLocaleDateString('id-ID', { dateStyle: 'short' })
}

function isSameDay(a: string, b: string) {
  return new Date(a).toDateString() === new Date(b).toDateString()
}

function isAfterToday(iso: string) {
  const endOfToday = new Date()
  endOfToday.setHours(23, 59, 59, 999)
  return new Date(iso) > endOfToday
}

export function ProductStockMovementsTable() {
  const [params, setParams] = useState<ProductStockMovementListParams>({
    page: 1,
    page_size: DEFAULT_TABLE_PAGE_SIZE,
    ordering: '-movement_at',
  })
  const [searchInput, setSearchInput] = useDebouncedSearch(setParams)

  const { data, isLoading, isError, error, isFetching } = useProductStockMovementsQuery(params)

  const rows = data?.results ?? []
  const total = data?.count ?? 0
  const pageSize = params.page_size ?? DEFAULT_TABLE_PAGE_SIZE
  const page = params.page ?? 1
  const totalPages = Math.max(1, Math.ceil(total / pageSize))

  const onOrderingChange = useMemo(() => createOrderingChangeHandler(setParams), [])

  const { sortHeader } = useTableSorting({
    ordering: params.ordering,
    defaultOrdering: '-movement_at',
    onOrderingChange,
  })

  const columns = useMemo<ColumnDef<ProductStockMovement>[]>(
    () => [
      {
        id: 'product',
        header: () => sortHeader('Produk / konteks', 'product__variant_name'),
        cell: ({ row }) => (
          <div>
            <span className="font-medium">{row.original.product_variant_name}</span>
            <span className="text-on-surface-variant block text-xs">
              {row.original.product_packaging_label.trim()
                ? packagingLabelWithMass(
                    row.original.product_packaging_label,
                    row.original.product_packaging_net_mass_kg
                  )
                : 'Mutasi massa (tanpa SKU)'}
            </span>
          </div>
        ),
      },
      {
        accessorKey: 'movement_type',
        header: () => sortHeader('Jenis', 'movement_type'),
        cell: ({ row }) =>
          row.original.movement_type === 'IN' ? (
            <Badge variant="default">Masuk</Badge>
          ) : (
            <Badge variant="secondary">Keluar</Badge>
          ),
      },
      {
        accessorKey: 'mass_grams',
        header: () => sortHeader('Massa utama (kg)', 'mass_grams'),
        cell: ({ row }) => (
          <span className="tabular-nums">
            {formatProductMassKgFromGrams(row.original.mass_grams)} kg
          </span>
        ),
      },
      {
        accessorKey: 'bonus_mass_grams',
        header: () => sortHeader('Bonus (kg)', 'bonus_mass_grams'),
        cell: ({ row }) => (
          <span className="tabular-nums">
            {formatProductMassKgFromGrams(row.original.bonus_mass_grams)} kg
          </span>
        ),
      },
      {
        accessorKey: 'total_mass_grams',
        header: () => sortHeader('Total baris (kg)', 'total_mass_grams'),
        cell: ({ row }) => (
          <div className="tabular-nums">
            <span>{formatProductMassKgFromGrams(row.original.total_mass_grams)} kg</span>
            {row.original.stock_component === 'TEPUNG' ? (
              <p className="text-on-surface-variant text-xs">Tepung</p>
            ) : Number(row.original.tepung_mass_grams) > 0 ? (
              <p className="text-on-surface-variant text-xs">
                Termasuk tepung {formatProductMassKgFromGrams(row.original.tepung_mass_grams)} kg
              </p>
            ) : row.original.stock_component === 'GORENG' ? (
              <p className="text-on-surface-variant text-xs">Bawang goreng</p>
            ) : null}
          </div>
        ),
      },
      {
        accessorKey: 'note',
        header: () => sortHeader('Catatan', 'note'),
        cell: ({ row }) => (
          <div className="max-w-[160px] space-y-0.5">
            <StockMovementNote
              kind="product"
              movementId={row.original.id}
              itemName={row.original.product_variant_name}
              note={row.original.note}
            />
            {row.original.sales_order != null && row.original.sales_order_code ? (
              <Link
                to={`/admin/pesanan/penjualan/${row.original.sales_order}`}
                className="text-primary text-xs font-medium hover:underline"
              >
                Lihat order {row.original.sales_order_code}
              </Link>
            ) : null}
          </div>
        ),
      },
      {
        accessorKey: 'movement_at',
        header: () => sortHeader('Waktu mutasi', 'movement_at', { preferDesc: true }),
        cell: ({ row }) => (
          <div className="space-y-0.5 text-sm whitespace-nowrap">
            {row.original.sales_order != null ? (
              // Bertanggal faktur; jamnya hanya jam pencatatan, jadi tidak ditampilkan.
              <p>{fmtDate(row.original.movement_at)}</p>
            ) : (
              <p>{fmtDt(row.original.movement_at)}</p>
            )}
            {isAfterToday(row.original.movement_at) ? (
              <Badge variant="outline">Terjadwal</Badge>
            ) : null}
            {!isSameDay(row.original.movement_at, row.original.created_at) ? (
              <p className="text-on-surface-variant text-xs">
                Dicatat {fmtDate(row.original.created_at)}
              </p>
            ) : null}
          </div>
        ),
      },
    ],
    [sortHeader]
  )

  /* eslint-disable-next-line react-hooks/incompatible-library */
  const table = useReactTable({
    data: rows,
    columns,
    getCoreRowModel: getCoreRowModel(),
    manualPagination: true,
    pageCount: totalPages,
  })

  const movementFilter = params.movement_type ?? 'all'

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
        <div className="flex min-w-0 flex-1 flex-col gap-2 sm:flex-row sm:items-end">
          <div className="relative max-w-md flex-1">
            <Search className="text-on-surface-variant pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2" />
            <Input
              placeholder="Cari varian, label kemasan, catatan…"
              value={searchInput}
              autoComplete="off"
              onChange={(e) => setSearchInput(e.target.value)}
              className="border-outline-variant pr-3 pl-10"
            />
          </div>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <DateRangePickerInput
          className="w-[min(100%,280px)]"
          startDate={params.start_date ?? ''}
          endDate={params.end_date ?? ''}
          placeholder="Semua tanggal"
          ariaLabel="Rentang tanggal mutasi"
          onChange={({ start, end }) =>
            setParams((p) => ({
              ...p,
              page: 1,
              start_date: start || undefined,
              end_date: end || undefined,
            }))
          }
        />
        <Select
          value={movementFilter}
          onValueChange={(v) =>
            setParams((p) => ({
              ...p,
              page: 1,
              movement_type: v === 'all' ? undefined : (v as StockMovementType),
            }))
          }
        >
          <SelectTrigger className="border-outline-variant w-[min(100%,12rem)]">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">Semua jenis</SelectItem>
            <SelectItem value="IN">Masuk</SelectItem>
            <SelectItem value="OUT">Keluar</SelectItem>
          </SelectContent>
        </Select>

        <Select
          value={String(pageSize)}
          onValueChange={(v) =>
            setParams((p) => ({
              ...p,
              page: 1,
              page_size: Number(v),
            }))
          }
        >
          <SelectTrigger className="border-outline-variant w-[min(100%,8rem)]">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {PAGE_SIZES.map((n) => (
              <SelectItem key={n} value={String(n)}>
                {n} / halaman
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      <div
        className={cn(
          'border-outline-variant bg-surface-container-lowest ambient-shadow overflow-x-auto rounded-xl border',
          isFetching && 'opacity-90'
        )}
      >
        {isError ? (
          <p className="text-destructive p-6 text-sm">
            {(error as Error)?.message ?? 'Gagal memuat data.'}
          </p>
        ) : isLoading ? (
          <p className="text-on-surface-variant p-6 text-sm">Memuat…</p>
        ) : (
          <Table>
            <TableHeader>
              {table.getHeaderGroups().map((hg) => (
                <TableRow key={hg.id} className="border-outline-variant hover:bg-transparent">
                  {hg.headers.map((h) => (
                    <TableHead key={h.id} className="text-on-surface-variant whitespace-nowrap">
                      {flexRender(h.column.columnDef.header, h.getContext())}
                    </TableHead>
                  ))}
                </TableRow>
              ))}
            </TableHeader>
            <TableBody>
              {table.getRowModel().rows.length === 0 ? (
                <TableRow className="border-outline-variant hover:bg-transparent">
                  <TableCell
                    colSpan={columns.length}
                    className="text-on-surface-variant py-10 text-center text-sm"
                  >
                    {params.start_date || params.end_date
                      ? 'Tidak ada mutasi pada rentang tanggal ini.'
                      : 'Belum ada mutasi produk.'}
                  </TableCell>
                </TableRow>
              ) : (
                table.getRowModel().rows.map((row) => (
                  <TableRow key={row.id} className="border-outline-variant">
                    {row.getVisibleCells().map((cell) => (
                      <TableCell key={cell.id}>
                        {flexRender(cell.column.columnDef.cell, cell.getContext())}
                      </TableCell>
                    ))}
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        )}
      </div>

      {total > 0 ? (
        <div className="text-on-surface-variant flex flex-col items-center justify-between gap-3 text-sm sm:flex-row">
          <span>
            Menampilkan {(page - 1) * pageSize + 1}–{Math.min(page * pageSize, total)} dari {total}
          </span>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={page <= 1}
              onClick={() => setParams((p) => ({ ...p, page: (p.page ?? 1) - 1 }))}
            >
              <ChevronLeft className="size-4" />
            </Button>
            <span className="tabular-nums">
              {page} / {totalPages}
            </span>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={page >= totalPages}
              onClick={() => setParams((p) => ({ ...p, page: (p.page ?? 1) + 1 }))}
            >
              <ChevronRight className="size-4" />
            </Button>
          </div>
        </div>
      ) : null}
    </div>
  )
}
