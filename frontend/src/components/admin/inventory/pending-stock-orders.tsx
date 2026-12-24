import { TriangleAlert } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'

import { parsePurchaseMutationError } from '@/components/admin/orders/purchase-mutation-error'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { useCommitSalesOrderStockMutation, useSalesOrdersQuery } from '@/hooks/use-purchase-query'
import { alert } from '@/lib/alert'
import { formatProductMassKgFromGrams } from '@/lib/format-product-mass'
import type { SalesOrder } from '@/types/purchase'

const LIST_PARAMS = { stock_pending: true, page_size: 100, ordering: 'invoice_date' }

function fmtDate(iso: string | null) {
  if (!iso) return 'Tanpa tanggal faktur'
  return new Date(`${iso}T00:00:00`).toLocaleDateString('id-ID', { dateStyle: 'medium' })
}

function orderMassGrams(order: SalesOrder) {
  return order.lines.reduce(
    (sum, l) => sum + Number(l.quantity) * Number(l.net_mass_kg ?? 0) * 1000,
    0
  )
}

/** Peringatan untuk admin/pimpinan: order terbuka yang stoknya belum dikurangi. */
export function PendingStockOrders() {
  const { data } = useSalesOrdersQuery(LIST_PARAMS)
  const mutation = useCommitSalesOrderStockMutation()
  const [selected, setSelected] = useState<SalesOrder | null>(null)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)

  if (!data?.count) return null

  async function handleConfirm() {
    if (!selected) return
    setErrorMessage(null)
    try {
      await mutation.mutateAsync(selected.id)
      alert.success('Stok dikurangi', selected.order_code)
      setSelected(null)
    } catch (err) {
      setErrorMessage(parsePurchaseMutationError(err))
    }
  }

  const pending = mutation.isPending

  return (
    <section className="rounded-xl border border-amber-300 bg-amber-50 text-amber-950">
      <div className="flex gap-3 p-4">
        <TriangleAlert className="mt-0.5 size-5 shrink-0 text-amber-700" aria-hidden />
        <div>
          <h2 className="text-sm font-semibold">
            {data.count.toLocaleString('id-ID')} order belum mengurangi stok
          </h2>
          <p className="mt-1 text-sm">
            Stok tidak cukup saat order ini diproses, jadi mutasinya belum ada. Cocokkan dengan stok
            fisik dan catat stok masuk bila perlu, lalu kurangi stoknya di sini.
          </p>
        </div>
      </div>
      <ul className="max-h-72 divide-y divide-amber-200 overflow-y-auto border-t border-amber-200">
        {data.results.map((order) => (
          <li key={order.id} className="flex items-center justify-between gap-3 px-4 py-2.5 text-sm">
            <div className="min-w-0">
              <Link
                to={`/admin/pesanan/penjualan/${order.id}`}
                className="font-medium underline-offset-2 hover:underline"
              >
                {order.order_code}
              </Link>
              <p className="truncate text-xs">
                {fmtDate(order.invoice_date)} · {order.customer_name} ·{' '}
                {formatProductMassKgFromGrams(orderMassGrams(order))} kg
              </p>
            </div>
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="shrink-0 bg-white"
              onClick={() => {
                setErrorMessage(null)
                setSelected(order)
              }}
            >
              Kurangi stok
            </Button>
          </li>
        ))}
      </ul>

      <Dialog open={selected != null} onOpenChange={(next) => !next && !pending && setSelected(null)}>
        <DialogContent className="border-outline-variant bg-card sm:max-w-md" showCloseButton>
          <DialogHeader>
            <DialogTitle>Kurangi stok untuk {selected?.order_code}?</DialogTitle>
            <DialogDescription>
              Stok utama berkurang {selected ? formatProductMassKgFromGrams(orderMassGrams(selected)) : 0} kg
              dan mutasinya bertanggal {fmtDate(selected?.invoice_date ?? null)}. Jangan lanjutkan bila
              barang ini sudah dikurangi lewat koreksi stok, karena akan terhitung dua kali.
            </DialogDescription>
          </DialogHeader>
          {errorMessage ? <p className="text-destructive text-sm">{errorMessage}</p> : null}
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={() => setSelected(null)} disabled={pending}>
              Batal
            </Button>
            <Button type="button" onClick={() => void handleConfirm()} disabled={pending}>
              {pending ? 'Memproses…' : 'Kurangi stok'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </section>
  )
}
