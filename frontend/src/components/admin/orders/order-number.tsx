import { orderDisplayNumber } from '@/lib/order-display-number'

/** Table cell: invoice number first, the internal order code underneath when it differs. */
export function OrderNumberCell({
  invoiceNumber,
  orderCode,
}: {
  invoiceNumber?: string | null
  orderCode: string
}) {
  const main = orderDisplayNumber({ invoice_number: invoiceNumber, order_code: orderCode })
  return (
    <div className="flex min-w-0 flex-col">
      <span className="font-mono text-sm font-medium">{main}</span>
      {main !== orderCode ? (
        <span className="text-on-surface-variant font-mono text-xs">{orderCode}</span>
      ) : null}
    </div>
  )
}
