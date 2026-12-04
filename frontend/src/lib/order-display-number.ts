/** Number shown to users for an order: the (editable) invoice number, else the auto order code. */
export function orderDisplayNumber(order: { invoice_number?: string | null; order_code: string }): string {
  return order.invoice_number?.trim() || order.order_code
}
