import { Panel } from '@/components/admin/analytics/analytics-ui'
import { formatIdr, toFiniteNumber } from '@/lib/format-idr'
import type { SalesPeriodReport } from '@/types/reports'

function fmtNumber(value: string | number, maximumFractionDigits = 2): string {
  return toFiniteNumber(value).toLocaleString('id-ID', { maximumFractionDigits })
}

/** Total penjualan periode terpilih, dengan rincian semua item yang terjual. */
export function SalesTotalPanel({
  report,
  loading,
  periodLabel,
}: {
  report: SalesPeriodReport | undefined
  loading: boolean
  periodLabel: string
}) {
  if (loading) {
    return (
      <Panel delay={80}>
        <div className="bg-surface-container-low h-12 w-72 max-w-full animate-pulse rounded-md" />
        <div className="bg-surface-container-low/70 mt-6 h-56 animate-pulse rounded-xl" />
      </Panel>
    )
  }
  if (!report) return null

  const { summary, items } = report
  const { total_idr: total, tax_idr: tax, order_count: orders } = summary
  const itemsTotal = items.reduce((sum, r) => sum + toFiniteNumber(r.revenue_idr), 0)
  const itemsQty = items.reduce((sum, r) => sum + toFiniteNumber(r.total_quantity), 0)

  const facts = [
    ['Order', orders.toLocaleString('id-ID')],
    ['Pelanggan', summary.customer_count.toLocaleString('id-ID')],
    ['Terjual', `${fmtNumber(summary.total_kg)} kg`],
    ['Rata-rata per order', orders > 0 ? formatIdr(Math.round(total / orders)) : '—'],
  ]

  return (
    <Panel delay={80} className="overflow-hidden p-0 md:p-0">
      <div className="flex flex-col gap-5 p-5 md:p-6 xl:flex-row xl:items-end xl:justify-between">
        <div className="min-w-0">
          <h2 className="text-on-surface text-[15px] font-semibold">Total penjualan</h2>
          <p className="text-on-surface mt-2 text-4xl leading-none font-bold tracking-[-0.03em] break-words tabular-nums md:text-5xl">
            {formatIdr(total)}
          </p>
          <p className="text-on-surface-variant mt-3 text-[13px]">
            {periodLabel} · menurut tanggal faktur, termasuk yang belum dibayar
          </p>
          <dl className="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-[13px]">
            <div className="flex gap-1.5">
              <dt className="text-on-surface-variant">Pembayaran diterima</dt>
              <dd className="text-on-surface font-semibold tabular-nums">
                {formatIdr(summary.paid_idr)} ({summary.paid_order_count})
              </dd>
            </div>
            <div className="flex gap-1.5">
              <dt className="text-on-surface-variant">Belum diterima</dt>
              <dd className="text-on-surface font-semibold tabular-nums">
                {formatIdr(summary.unpaid_idr)} ({summary.unpaid_order_count})
              </dd>
            </div>
          </dl>
        </div>
        <dl className="grid grid-cols-2 gap-x-8 gap-y-3 sm:grid-cols-4 xl:shrink-0 xl:grid-cols-[repeat(4,auto)]">
          {facts.map(([label, value]) => (
            <div key={label}>
              <dt className="text-on-surface-variant text-xs">{label}</dt>
              <dd className="text-on-surface mt-0.5 text-base font-semibold whitespace-nowrap tabular-nums">
                {value}
              </dd>
            </div>
          ))}
        </dl>
      </div>

      {items.length === 0 ? (
        <p className="text-on-surface-variant border-outline-variant/60 border-t px-5 py-8 text-center text-sm md:px-6">
          Belum ada penjualan pada periode ini.
        </p>
      ) : (
        <div className="border-outline-variant/60 max-h-[480px] overflow-auto border-t">
          <table className="w-full text-[13px] [&_td]:px-3 [&_td]:py-2.5 [&_td:first-child]:pl-5 md:[&_td:first-child]:pl-6 [&_td:last-child]:pr-5 md:[&_td:last-child]:pr-6 [&_th]:px-3 [&_th]:py-2.5 [&_th:first-child]:pl-5 md:[&_th:first-child]:pl-6 [&_th:last-child]:pr-5 md:[&_th:last-child]:pr-6">
            <thead className="text-on-surface-variant sticky top-0 z-10 bg-white text-xs shadow-[0_1px_0_rgb(15_23_42/0.08)]">
              <tr>
                <th className="text-left font-medium">Item</th>
                <th className="hidden text-right font-medium sm:table-cell">Kemasan</th>
                <th className="text-right font-medium">Kg</th>
                <th className="text-right font-medium">Penjualan</th>
                <th className="hidden text-right font-medium sm:table-cell">Porsi</th>
              </tr>
            </thead>
            <tbody className="divide-outline-variant/40 divide-y tabular-nums">
              {items.map((r) => {
                const revenue = toFiniteNumber(r.revenue_idr)
                return (
                  <tr key={r.product_packaging_id}>
                    <td className="min-w-32">
                      <span className="text-on-surface font-medium">
                        {r.product_packaging__product__variant_name}
                      </span>
                      <span className="text-on-surface-variant"> · {r.product_packaging__label}</span>
                    </td>
                    <td className="hidden text-right sm:table-cell">{fmtNumber(r.total_quantity)}</td>
                    <td className="text-right whitespace-nowrap">{fmtNumber(r.total_kg)}</td>
                    <td className="text-on-surface text-right font-semibold whitespace-nowrap">
                      {formatIdr(Math.round(revenue))}
                    </td>
                    <td className="text-on-surface-variant hidden text-right sm:table-cell">
                      {itemsTotal > 0 ? `${fmtNumber((revenue / itemsTotal) * 100, 1)}%` : '—'}
                    </td>
                  </tr>
                )
              })}
            </tbody>
            <tfoot className="text-on-surface sticky bottom-0 bg-white font-bold tabular-nums shadow-[0_-1px_0_rgb(15_23_42/0.12)]">
              <tr>
                <td>{tax > 0 ? 'Total item (sebelum pajak)' : 'Total'}</td>
                <td className="hidden text-right sm:table-cell">{fmtNumber(itemsQty)}</td>
                <td className="text-right whitespace-nowrap">{fmtNumber(summary.total_kg)}</td>
                <td className="text-right whitespace-nowrap">
                  {formatIdr(tax > 0 ? summary.subtotal_idr : total)}
                </td>
                <td className="hidden text-right sm:table-cell">100%</td>
              </tr>
            </tfoot>
          </table>
        </div>
      )}
    </Panel>
  )
}
