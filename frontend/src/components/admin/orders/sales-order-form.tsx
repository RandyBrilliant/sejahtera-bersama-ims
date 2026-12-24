import { useMemo, useRef, useState } from 'react'
import { ChevronDown, Minus, Plus, Search, Trash2 } from 'lucide-react'
import { PageBackLink } from '@/components/navigation/page-back-link'

import { parsePurchaseMutationError } from '@/components/admin/orders/purchase-mutation-error'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { RegionalPhoneInput } from '@/components/ui/regional-phone-input'
import { DatePickerInput } from '@/components/ui/date-picker-input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { CurrencyInput } from '@/components/ui/currency-input'
import { alert } from '@/lib/alert'
import { formatIdr } from '@/lib/format-idr'
import { formatDecimalId, parseDecimalLike } from '@/lib/format-number-id'
import {
  formatKgInputValue,
  formatOneKemasanMass,
  kgFromPackageQty,
  packageQtyFromKg,
  packagingLabelWithMass,
} from '@/lib/format-packaging-mass'
import { formatProductMassKgFromGrams } from '@/lib/format-product-mass'
import { cn } from '@/lib/utils'
import { useAuth } from '@/hooks/use-auth'
import { useDebouncedValue } from '@/hooks/use-debounced-value'
import { useProductPackagingListQuery } from '@/hooks/use-inventory-query'
import {
  useCreateCustomerMutation,
  useCreateSalesOrderMutation,
  useCustomerQuery,
  useCustomersQuery,
  useSalesOrderQuery,
  useSalesOrdersQuery,
  useUpdateSalesOrderMutation,
  useWilayahQuery,
} from '@/hooks/use-purchase-query'
import { canEditOrderLines } from '@/constants/order-status'
import { PACKAGING_TYPE_LABEL, PACKAGING_TYPES } from '@/constants/packaging-types'
import type { PackagingType, ProductPackaging } from '@/types/inventory'
import type { Customer, SalesOrder, SalesOrderLineInput } from '@/types/purchase'

const listParams = { page: 1, page_size: 500 } as const

/** Customer picker searches server-side; the API caps pages at 100 rows. */
const CUSTOMER_PICKER_PAGE_SIZE = 50

/** Default invoice date: H+1, skipping Sunday (orders made on Saturday land on Monday). */
function isoTomorrowLocal(): string {
  const d = new Date()
  d.setDate(d.getDate() + 1)
  if (d.getDay() === 0) d.setDate(d.getDate() + 1)
  const yyyy = d.getFullYear()
  const mm = String(d.getMonth() + 1).padStart(2, '0')
  const dd = String(d.getDate()).padStart(2, '0')
  return `${yyyy}-${mm}-${dd}`
}

/** Stem matching backend `next_order_code` for the transaction date (YYYY-MM-DD): SO-20260725 */
function salesOrderCodeStem(invoiceDate: string): string {
  const ymd = /^\d{4}-\d{2}-\d{2}$/.test(invoiceDate) ? invoiceDate : isoTomorrowLocal()
  return `SO-${ymd.replaceAll('-', '')}`
}

/** Next sequential code for the day: SO-20260725-0001 */
function nextSalesOrderCode(existingCodes: string[], stem: string): string {
  let max = 0
  for (const code of existingCodes) {
    if (!code.startsWith(`${stem}-`)) continue
    const seq = Number.parseInt(code.split('-').at(-1) ?? '', 10)
    if (Number.isFinite(seq) && seq > max) max = seq
  }
  return `${stem}-${String(max + 1).padStart(4, '0')}`
}

/** Customers matching `term` (name, phone, address, wilayah), names starting with it first. */
function rankCustomerMatches(customers: Customer[], term: string): Customer[] {
  const q = term.trim().toUpperCase()
  if (!q) return customers
  const rank = (c: Customer): number => {
    const name = c.name.toUpperCase()
    if (name.startsWith(q)) return 0
    if (name.includes(q)) return 1
    const other = [c.phone, c.address, c.notes, c.wilayah_name ?? ''].join(' ').toUpperCase()
    return other.includes(q) ? 2 : -1
  }
  return customers
    .map((c) => ({ c, r: rank(c) }))
    .filter((x) => x.r >= 0)
    .sort((a, b) => a.r - b.r)
    .map((x) => x.c)
}

/** Cart line. One kemasan may appear on several lines, each with its own jenis. */
type CartItem = {
  /** Client-only row id (stable across jenis / qty edits). */
  uid: string
  product_packaging: number
  /** Jenis kemasan luar untuk baris ini (tidak memengaruhi stok). */
  packaging_type: PackagingType
  /** Berat yang dipesan (kg). Dikonversi ke jumlah kemasan saat simpan. */
  massKg: string
  /** Optional custom price per kg (IDR) for this order; blank = product default. */
  unit_price_per_kg_idr: string
}

const WAITING_STOCK_MESSAGE =
  'Stok belum cukup, jadi belum dikurangi. Admin dapat memprosesnya di Gudang → Mutasi produk.'

let cartUidSeq = 0
function newCartUid(): string {
  cartUidSeq += 1
  return `line-${cartUidSeq}`
}

/** Jenis not yet used by another line of the same kemasan (backend allows one line per pair). */
function freePackagingTypes(cart: CartItem[], packagingId: number, exceptUid?: string): PackagingType[] {
  const used = new Set(
    cart
      .filter((it) => it.product_packaging === packagingId && it.uid !== exceptUid)
      .map((it) => it.packaging_type)
  )
  return PACKAGING_TYPES.filter((t) => !used.has(t))
}

function massKgOf(pkg: ProductPackaging | undefined): number {
  if (!pkg) return 0
  const m = Number(String(pkg.net_mass_kg).replace(',', '.'))
  return Number.isFinite(m) ? m : 0
}

function perKgFromLine(unitPriceIdr: number, netMassKg: string | undefined): string {
  const unit = Number(unitPriceIdr)
  const mass = Number(String(netMassKg ?? '').replace(',', '.'))
  if (!Number.isFinite(unit) || !Number.isFinite(mass) || mass <= 0) return ''
  return String(Math.round(unit / mass))
}

function fmtKgLabel(netMassKg: string): string {
  const kg = Number(String(netMassKg).replace(',', '.'))
  return Number.isFinite(kg)
    ? `${kg.toLocaleString('id-ID', { maximumFractionDigits: 6 })} kg`
    : netMassKg
}

function fmtKg(kg: number): string {
  return Number.isFinite(kg)
    ? kg.toLocaleString('id-ID', { maximumFractionDigits: 3 })
    : '0'
}

function RequiredAsterisk() {
  return (
    <span className="text-destructive" aria-hidden>
      {' '}
      *
    </span>
  )
}

function cartFromInitial(order: SalesOrder | null, allowCustomPrice: boolean): CartItem[] {
  if (!order?.lines?.length) return []
  return order.lines.map((l) => {
    const qty = parseDecimalLike(l.quantity)
    const unitKg = parseDecimalLike(l.net_mass_kg ?? '0')
    const massKg = formatKgInputValue(kgFromPackageQty(qty, unitKg))
    if (!allowCustomPrice) {
      return {
        uid: newCartUid(),
        product_packaging: l.product_packaging,
        packaging_type: l.packaging_type,
        massKg,
        unit_price_per_kg_idr: '',
      }
    }
    const mass = Number(String(l.net_mass_kg ?? '').replace(',', '.'))
    const perKgDefault = l.price_per_kg_idr ?? null
    // Newer lines store the exact per-kg price; older ones only have the rounded package price.
    const storedPerKg = l.unit_price_per_kg_idr ?? null
    let isCustom: boolean
    if (storedPerKg != null) {
      isCustom = perKgDefault == null || storedPerKg !== perKgDefault
    } else {
      const defaultUnit =
        perKgDefault != null && Number.isFinite(mass) && mass > 0
          ? Math.round(perKgDefault * mass)
          : null
      isCustom = defaultUnit == null || l.unit_price_idr !== defaultUnit
    }
    const customPerKg =
      storedPerKg != null ? String(storedPerKg) : perKgFromLine(l.unit_price_idr, l.net_mass_kg)
    return {
      uid: newCartUid(),
      product_packaging: l.product_packaging,
      packaging_type: l.packaging_type,
      massKg,
      unit_price_per_kg_idr: isCustom ? customPerKg : '',
    }
  })
}

type InnerProps = {
  mode: 'create' | 'edit'
  orderId?: number
  initial: SalesOrder | null
  onCancel: () => void
  onSaved: (id: number) => void
}

function SalesOrderFormInner({ mode, orderId, initial, onCancel, onSaved }: InnerProps) {
  const { user } = useAuth()
  const isSalesStaff = user?.role === 'SALES_STAFF'
  const canSetCustomPrice = !isSalesStaff
  /** Sales may only change cart lines when editing — nota header stays locked. */
  const lockNotaDetails = mode === 'edit' && isSalesStaff

  const [customerSearch, setCustomerSearch] = useState('')
  /** Result list under the customer field; open while the field is focused. */
  const [customerDropdownOpen, setCustomerDropdownOpen] = useState(false)
  /** Name of the customer picked in this form (shown before the customer detail loads). */
  const [pickedCustomerName, setPickedCustomerName] = useState<string | null>(null)
  const customerSearchInputRef = useRef<HTMLInputElement>(null)
  const debouncedCustomerSearch = useDebouncedValue(customerSearch.trim(), 200)
  const customersQuery = useCustomersQuery({
    page: 1,
    page_size: CUSTOMER_PICKER_PAGE_SIZE,
    is_active: true,
    ordering: 'name',
    search: (customerDropdownOpen && debouncedCustomerSearch) || undefined,
  })
  const wilayahQuery = useWilayahQuery({ page: 1, page_size: 200, ordering: 'name' })
  const packagingQuery = useProductPackagingListQuery(listParams)


  const customers = useMemo(() => customersQuery.data?.results ?? [], [customersQuery.data?.results])
  const customersHasMore = (customersQuery.data?.count ?? 0) > customers.length
  /** Filter the loaded customers on every keystroke so results update instantly. */
  const visibleCustomers = useMemo(
    () => (customerDropdownOpen ? rankCustomerMatches(customers, customerSearch) : customers),
    [customers, customerSearch, customerDropdownOpen]
  )
  const packagingRows = useMemo(
    () => packagingQuery.data?.results ?? [],
    [packagingQuery.data?.results]
  )
  const packagingById = useMemo(() => {
    const map = new Map<number, ProductPackaging>()
    for (const p of packagingRows) map.set(p.id, p)
    return map
  }, [packagingRows])

  const [customerId, setCustomerId] = useState<number | ''>(() =>
    initial?.customer != null ? initial.customer : ''
  )
  const customerInList = customers.find((c) => c.id === customerId)
  // The picker only holds the current search page, so fetch the chosen customer when it is not in it.
  const customerDetailQuery = useCustomerQuery(
    customerId === '' ? null : customerId,
    customerId !== '' && !customerInList
  )
  const selectedCustomer =
    customerInList ?? (customerDetailQuery.data?.id === customerId ? customerDetailQuery.data : undefined)
  const selectedCustomerName =
    selectedCustomer?.name ??
    pickedCustomerName ??
    (initial && initial.customer === customerId ? initial.customer_name : undefined)
  const [invoiceNumber, setInvoiceNumber] = useState(() => initial?.invoice_number ?? '')
  const [invoiceDate, setInvoiceDate] = useState(() =>
    initial?.invoice_date ? initial.invoice_date.slice(0, 10) : isoTomorrowLocal()
  )

  // The SO number follows the transaction date, so preview the next number for that date.
  const soCodeStem = salesOrderCodeStem(invoiceDate)
  const sameDayOrdersQuery = useSalesOrdersQuery(
    { page: 1, page_size: 100, search: soCodeStem, ordering: '-order_code' },
    mode === 'create'
  )
  const previewInvoiceNumber = useMemo(() => {
    const codes = (sameDayOrdersQuery.data?.results ?? []).map((o) => o.order_code)
    return nextSalesOrderCode(codes, soCodeStem)
  }, [sameDayOrdersQuery.data?.results, soCodeStem])
  const [notes, setNotes] = useState(() =>
    initial?.notes != null ? initial.notes.toUpperCase() : ''
  )
  const [cart, setCart] = useState<CartItem[]>(() => cartFromInitial(initial, canSetCustomPrice))
  const [expandedCustom, setExpandedCustom] = useState<Set<string>>(new Set())
  /** Newly tapped line: its kg field takes focus so the amount can be typed right away. */
  const [focusUid, setFocusUid] = useState<string | null>(null)

  const [catalogSearch, setCatalogSearch] = useState('')
  const [variantFilter, setVariantFilter] = useState<string>('__all')
  const [fakturOpen, setFakturOpen] = useState(false)

  const [customerModalOpen, setCustomerModalOpen] = useState(false)
  const [newCustomerName, setNewCustomerName] = useState('')
  const [newCustomerPhone, setNewCustomerPhone] = useState('')
  const [newCustomerAddress, setNewCustomerAddress] = useState('')
  const [newCustomerNotes, setNewCustomerNotes] = useState('')
  const [newCustomerWilayahId, setNewCustomerWilayahId] = useState('__none')

  const createCustomerMut = useCreateCustomerMutation()
  const createMut = useCreateSalesOrderMutation()
  const updateMut = useUpdateSalesOrderMutation(orderId ?? 0)
  const pending = createMut.isPending || updateMut.isPending


  const activePackaging = useMemo(
    () => packagingRows.filter((p) => p.is_active),
    [packagingRows]
  )

  const variants = useMemo(() => {
    const set = new Set<string>()
    for (const p of activePackaging) set.add(p.product_variant_name)
    return Array.from(set).sort((a, b) => a.localeCompare(b, 'id-ID'))
  }, [activePackaging])

  const filteredPackaging = useMemo(() => {
    const q = catalogSearch.trim().toLowerCase()
    return activePackaging.filter((p) => {
      if (variantFilter !== '__all' && p.product_variant_name !== variantFilter) return false
      if (!q) return true
      return (
        p.product_variant_name.toLowerCase().includes(q) ||
        p.label.toLowerCase().includes(q) ||
        (p.sku ?? '').toLowerCase().includes(q)
      )
    })
  }, [activePackaging, catalogSearch, variantFilter])

  const cartKgById = useMemo(() => {
    const map = new Map<number, number>()
    for (const it of cart) {
      const kg = parseDecimalLike(it.massKg) || 0
      map.set(it.product_packaging, (map.get(it.product_packaging) ?? 0) + kg)
    }
    return map
  }, [cart])

  function pricePerKgFor(item: CartItem): number {
    const custom = item.unit_price_per_kg_idr.trim()
    if (custom) {
      const perKg = Number(custom)
      if (Number.isFinite(perKg) && perKg > 0) return perKg
    }
    return packagingById.get(item.product_packaging)?.price_per_kg_idr ?? 0
  }

  function lineTotalFor(item: CartItem): number {
    const kg = parseDecimalLike(item.massKg) || 0
    const perKg = pricePerKgFor(item)
    if (kg <= 0 || perKg <= 0) return 0
    return Math.round(kg * perKg)
  }

  const grandTotal = useMemo(() => {
    return cart.reduce((sum, it) => sum + lineTotalFor(it), 0)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cart, packagingById])

  const totalKg = useMemo(
    () => cart.reduce((sum, it) => sum + (parseDecimalLike(it.massKg) || 0), 0),
    [cart]
  )

  const totalKgLabel = totalKg.toLocaleString('id-ID', { maximumFractionDigits: 3 })

  const variantMassWarnings = useMemo(() => {
    const byProduct = new Map<
      number,
      { name: string; availableG: number; cartG: number }
    >()
    for (const it of cart) {
      const pkg = packagingById.get(it.product_packaging)
      if (!pkg) continue
      const lineG = (parseDecimalLike(it.massKg) || 0) * 1000
      const availableG = Number(pkg.product_remaining_mass_grams)
      const cur = byProduct.get(pkg.product) ?? {
        name: pkg.product_variant_name,
        availableG: Number.isFinite(availableG) ? availableG : 0,
        cartG: 0,
      }
      cur.cartG += lineG
      byProduct.set(pkg.product, cur)
    }
    return [...byProduct.values()].filter((v) => v.cartG > v.availableG + 0.5)
  }, [cart, packagingById])

  /** Catalog tap: always a new line (one kemasan), on the first jenis still free for it. */
  function addToCart(id: number) {
    const free = freePackagingTypes(cart, id)
    if (free.length === 0) {
      alert.info(
        'Semua jenis sudah ada',
        'Kemasan ini sudah ada di keranjang untuk setiap jenis. Ubah jumlah di baris yang ada.'
      )
      return
    }
    const unitKg = massKgOf(packagingById.get(id))
    const step = unitKg > 0 ? unitKg : 0.1
    const uid = newCartUid()
    setCart((prev) => [
      ...prev,
      {
        uid,
        product_packaging: id,
        packaging_type: free[0],
        massKg: formatKgInputValue(step),
        unit_price_per_kg_idr: '',
      },
    ])
    setFocusUid(uid)
  }

  function stepMassKg(key: string, deltaPacks: number) {
    setCart((prev) =>
      prev.flatMap((it) => {
        if (it.uid !== key) return [it]
        const unitKg = massKgOf(packagingById.get(it.product_packaging))
        const step = unitKg > 0 ? unitKg : 0.1
        const next = (parseDecimalLike(it.massKg) || 0) + deltaPacks * step
        if (next <= 1e-9) return []
        return [{ ...it, massKg: formatKgInputValue(next) }]
      })
    )
  }

  function setMassKg(key: string, raw: string) {
    const cleaned = raw.replace(/[^\d.,]/g, '')
    setCart((prev) => prev.map((it) => (it.uid === key ? { ...it, massKg: cleaned } : it)))
  }

  /** Switch jenis; jenis already used by another line of this kemasan are disabled in the UI. */
  function setLinePackagingType(key: string, type: PackagingType) {
    setCart((prev) => {
      const source = prev.find((it) => it.uid === key)
      if (!source || source.packaging_type === type) return prev
      if (!freePackagingTypes(prev, source.product_packaging, key).includes(type)) return prev
      return prev.map((it) => (it.uid === key ? { ...it, packaging_type: type } : it))
    })
  }

  function removeItem(key: string) {
    setCart((prev) => prev.filter((it) => it.uid !== key))
    setExpandedCustom((prev) => {
      const next = new Set(prev)
      next.delete(key)
      return next
    })
  }

  function setCustomPerKg(key: string, val: string) {
    setCart((prev) =>
      prev.map((it) => (it.uid === key ? { ...it, unit_price_per_kg_idr: val } : it))
    )
  }

  function toggleCustom(key: string) {
    setExpandedCustom((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  async function handleCreateCustomerFromModal(e: React.FormEvent) {
    e.preventDefault()
    const name = newCustomerName.trim()
    const address = newCustomerAddress.trim().toUpperCase()
    if (!name) {
      alert.error('Validasi', 'Nama pelanggan wajib diisi.')
      return
    }
    if (!address) {
      alert.error('Validasi', 'Alamat pelanggan wajib diisi.')
      return
    }
    try {
      const created = await createCustomerMut.mutateAsync({
        name,
        phone: newCustomerPhone.trim() || undefined,
        address,
        wilayah: newCustomerWilayahId === '__none' ? null : Number(newCustomerWilayahId),
        notes: newCustomerNotes.trim().toUpperCase() || undefined,
        is_active: true,
      })
      setCustomerId(created.id)
      setPickedCustomerName(created.name)
      setCustomerSearch('')
      setCustomerDropdownOpen(false)
      setCustomerModalOpen(false)
      setNewCustomerName('')
      setNewCustomerPhone('')
      setNewCustomerAddress('')
      setNewCustomerNotes('')
      setNewCustomerWilayahId('__none')
      void customersQuery.refetch()
      alert.success('Berhasil', 'Pelanggan baru ditambahkan.')
    } catch (err) {
      alert.error('Gagal menambah pelanggan', parsePurchaseMutationError(err))
    }
  }

  async function handleSubmit() {
    if (customerId === '') {
      alert.error('Validasi', 'Pilih pelanggan terlebih dulu.')
      return
    }
    if (cart.length === 0) {
      alert.error('Validasi', 'Keranjang masih kosong. Pilih produk terlebih dulu.')
      return
    }
    const payloadLines: SalesOrderLineInput[] = []
    for (const it of cart) {
      const pkg = packagingById.get(it.product_packaging)
      const massNum = parseDecimalLike(it.massKg)
      const unitKg = massKgOf(pkg)
      const qtyNum = packageQtyFromKg(massNum, unitKg)
      if (!it.massKg.trim() || !Number.isFinite(massNum) || massNum <= 0 || !Number.isFinite(qtyNum) || qtyNum < 0.001) {
        alert.error(
          'Validasi',
          `Berat (kg) tidak valid untuk ${pkg?.product_variant_name ?? 'produk'} ${pkg?.label ?? ''}.`
        )
        return
      }
      const line: SalesOrderLineInput = {
        product_packaging: it.product_packaging,
        packaging_type: it.packaging_type,
        quantity: String(qtyNum),
      }
      if (canSetCustomPrice) {
        const priceRaw = it.unit_price_per_kg_idr.trim()
        if (priceRaw) line.unit_price_per_kg_idr = Number(priceRaw)
      }
      payloadLines.push(line)
    }

    const body = lockNotaDetails
      ? { invoice_number: invoiceNumber.trim() || undefined, lines: payloadLines }
      : {
          customer: customerId as number,
          invoice_number: invoiceNumber.trim() || undefined,
          invoice_date: invoiceDate || null,
          notes: notes.trim().toUpperCase(),
          lines: payloadLines,
        }

    try {
      if (mode === 'create') {
        const o = await createMut.mutateAsync({
          customer: customerId as number,
          invoice_number: invoiceNumber.trim() || undefined,
          invoice_date: invoiceDate || null,
          notes: notes.trim().toUpperCase(),
          lines: payloadLines,
        })
        if (o.stock_committed_at) alert.success('Berhasil', 'Order penjualan dibuat.')
        else alert.warning('Order dibuat, menunggu stok', WAITING_STOCK_MESSAGE)
        onSaved(o.id)
      } else {
        if (!orderId) return
        const o = await updateMut.mutateAsync(body)
        if (o.stock_committed_at) alert.success('Berhasil', 'Order penjualan diperbarui.')
        else alert.warning('Order diperbarui, menunggu stok', WAITING_STOCK_MESSAGE)
        onSaved(orderId)
      }
    } catch (err) {
      alert.error('Gagal menyimpan', parsePurchaseMutationError(err))
    }
  }


  return (
    <>
      <div className="grid gap-4 pb-24 lg:grid-cols-[1fr_minmax(340px,400px)] lg:items-start lg:pb-0">
        {/* LEFT: product catalog — after pelanggan on mobile */}
        <Card className="border-outline-variant bg-card order-2 lg:order-none">
          <CardHeader className="border-outline-variant space-y-3 border-b pb-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <CardTitle className="text-base">Katalog produk</CardTitle>
              <span className="text-on-surface-variant text-xs">
                Ketuk untuk menambah. Isi berat dalam kg di keranjang
              </span>
            </div>
            <div className="relative">
              <Search className="text-on-surface-variant pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2" />
              <Input
                value={catalogSearch}
                autoComplete="off"
                onChange={(e) => setCatalogSearch(e.target.value)}
                placeholder="Cari varian, kemasan, atau SKU…"
                className="border-outline-variant pr-3 pl-10"
                disabled={pending}
              />
            </div>
            {variants.length > 0 ? (
              <div className="flex flex-nowrap gap-2 overflow-x-auto pb-1">
                <button
                  type="button"
                  onClick={() => setVariantFilter('__all')}
                  className={cn(
                    'shrink-0 rounded-full border px-3 py-1 text-xs font-medium',
                    variantFilter === '__all'
                      ? 'border-primary bg-primary/10 text-primary'
                      : 'border-outline-variant text-on-surface-variant hover:bg-surface-container-low'
                  )}
                >
                  Semua
                </button>
                {variants.map((v) => (
                  <button
                    key={v}
                    type="button"
                    onClick={() => setVariantFilter(v)}
                    className={cn(
                      'shrink-0 rounded-full border px-3 py-1 text-xs font-medium',
                      variantFilter === v
                        ? 'border-primary bg-primary/10 text-primary'
                        : 'border-outline-variant text-on-surface-variant hover:bg-surface-container-low'
                    )}
                  >
                    {v}
                  </button>
                ))}
              </div>
            ) : null}
          </CardHeader>
          <CardContent className="pt-4">
            {packagingQuery.isLoading ? (
              <p className="text-on-surface-variant text-sm">Memuat katalog…</p>
            ) : filteredPackaging.length === 0 ? (
              <p className="text-on-surface-variant py-10 text-center text-sm">
                Tidak ada kemasan yang cocok.
              </p>
            ) : (
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:max-h-[64vh] lg:overflow-y-auto xl:grid-cols-4">
                {filteredPackaging.map((p) => {
                  const inCartKg = cartKgById.get(p.id) ?? 0
                  return (
                    <button
                      key={p.id}
                      type="button"
                      onClick={() => addToCart(p.id)}
                      disabled={pending}
                      className={cn(
                        'group border-outline-variant bg-surface-container-lowest relative flex flex-col rounded-xl border p-3 text-left transition',
                        'hover:border-primary/60 hover:bg-primary/5 focus-visible:border-ring focus-visible:ring-ring/30 focus-visible:ring-[3px] focus-visible:outline-none',
                        inCartKg > 0 && 'border-primary/50 bg-primary/5'
                      )}
                    >
                      {inCartKg > 0 ? (
                        <Badge className="absolute top-2 right-2 tabular-nums">
                          {fmtKg(inCartKg)} kg
                        </Badge>
                      ) : null}
                      <span className="text-on-surface-variant truncate text-xs">
                        {p.product_variant_name}
                      </span>
                      {/* Label + berat at the same size: one label can exist with several berat. */}
                      <span className="text-on-surface truncate text-base leading-tight font-bold">
                        {p.label}
                      </span>
                      <span className="text-on-surface text-base leading-tight font-bold tabular-nums">
                        {fmtKgLabel(p.net_mass_kg)}
                      </span>
                      <span className="text-primary mt-1 font-semibold tabular-nums">
                        {formatIdr(p.total_price_idr)}
                      </span>
                      <span className="text-on-surface-variant mt-0.5 text-[11px]">
                        Stok utama:{' '}
                        {formatProductMassKgFromGrams(p.product_remaining_mass_grams, 3)} kg
                      </span>
                    </button>
                  )
                })}
              </div>
            )}
          </CardContent>
        </Card>

        {/* RIGHT: cart / order — pelanggan first on mobile, then katalog, then keranjang */}
        <div className="contents lg:sticky lg:top-4 lg:block lg:space-y-3">
          <Card className="border-outline-variant bg-card order-1 lg:order-none">
            <CardContent className="space-y-2 p-4">
              <Label htmlFor="so-customer-search" className="text-xs">
                Pelanggan
                <RequiredAsterisk />
              </Label>
              {lockNotaDetails ? (
                <>
                  <div className="border-outline-variant bg-surface-container-low rounded-lg border px-3 py-2 text-sm">
                    {selectedCustomerName ?? (customerId !== '' ? 'Memuat…' : '—')}
                  </div>
                  {selectedCustomer ? (
                    <p className="text-on-surface-variant line-clamp-2 text-xs">
                      {[selectedCustomer.address, selectedCustomer.wilayah_name, selectedCustomer.phone]
                        .filter(Boolean)
                        .join(' · ') || 'Tanpa detail'}
                    </p>
                  ) : null}
                  <p className="text-on-surface-variant text-[11px]">
                    Detail nota tidak dapat diubah. Anda hanya dapat mengubah item pesanan dan nomor faktur.
                  </p>
                </>
              ) : (
                <>
              <div className="relative">
                <Input
                  ref={customerSearchInputRef}
                  id="so-customer-search"
                  role="combobox"
                  aria-expanded={customerDropdownOpen}
                  aria-controls="so-customer-results"
                  autoComplete="off"
                  value={customerDropdownOpen ? customerSearch : (selectedCustomerName ?? '')}
                  placeholder={
                    customerDropdownOpen && selectedCustomerName
                      ? selectedCustomerName
                      : 'Ketik nama pelanggan…'
                  }
                  onFocus={() => {
                    setCustomerSearch('')
                    setCustomerDropdownOpen(true)
                  }}
                  onBlur={() => setCustomerDropdownOpen(false)}
                  onChange={(e) => {
                    setCustomerSearch(e.target.value)
                    setCustomerDropdownOpen(true)
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Escape') {
                      e.currentTarget.blur()
                    } else if (e.key === 'Enter') {
                      // Enter picks the top result instead of submitting the order.
                      e.preventDefault()
                      const first = visibleCustomers[0]
                      if (customerDropdownOpen && first) {
                        setCustomerId(first.id)
                        setPickedCustomerName(first.name)
                        e.currentTarget.blur()
                      }
                    }
                  }}
                  disabled={pending}
                  className="border-outline-variant"
                />
                {customerDropdownOpen ? (
                  <div
                    id="so-customer-results"
                    role="listbox"
                    // Keep focus in the field so clicking a result does not close the list first.
                    onMouseDown={(e) => e.preventDefault()}
                    className="border-outline-variant bg-surface-container-lowest absolute inset-x-0 top-full z-50 mt-1 grid gap-2 rounded-md border p-2 shadow-md"
                  >
                    <div className="border-outline-variant max-h-64 overflow-auto rounded-md border">
                      {customersQuery.isLoading ? (
                        <div className="text-on-surface-variant p-3 text-sm">Memuat pelanggan…</div>
                      ) : visibleCustomers.length === 0 ? (
                        <div className="text-on-surface-variant p-3 text-sm">
                          {customersQuery.isFetching ? 'Mencari…' : 'Pelanggan tidak ditemukan.'}
                        </div>
                      ) : (
                        visibleCustomers.map((c) => {
                          const selected = customerId === c.id
                          return (
                            <button
                              key={c.id}
                              type="button"
                              role="option"
                              aria-selected={selected}
                              className={cn(
                                'w-full border-b px-3 py-2 text-left text-sm last:border-b-0',
                                selected
                                  ? 'bg-primary/10 border-primary/30 text-primary'
                                  : 'hover:bg-surface-container-low border-outline-variant text-on-surface'
                              )}
                              onClick={() => {
                                setCustomerId(c.id)
                                setPickedCustomerName(c.name)
                                customerSearchInputRef.current?.blur()
                              }}
                              disabled={pending}
                            >
                              <div className="font-medium">{c.name}</div>
                              <div className="text-on-surface-variant truncate text-xs">
                                {[c.wilayah_name, c.phone || 'Tanpa telepon', c.address || 'Tanpa alamat']
                                  .filter(Boolean)
                                  .join(' · ')}
                              </div>
                            </button>
                          )
                        })
                      )}
                    </div>
                    {customersHasMore ? (
                      <p className="text-on-surface-variant px-1 text-[11px]">
                        Menampilkan sebagian dari {customersQuery.data?.count} pelanggan — ketik nama
                        untuk mencari.
                      </p>
                    ) : null}
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => {
                        customerSearchInputRef.current?.blur()
                        setCustomerModalOpen(true)
                      }}
                      disabled={pending}
                      className="justify-start"
                    >
                      + Tambah pelanggan baru
                    </Button>
                  </div>
                ) : null}
              </div>
              {selectedCustomer ? (
                <p className="text-on-surface-variant line-clamp-2 text-xs">
                  {[selectedCustomer.address, selectedCustomer.wilayah_name, selectedCustomer.phone]
                    .filter(Boolean)
                    .join(' · ') || 'Tanpa detail'}
                </p>
              ) : null}
                </>
              )}
            </CardContent>
          </Card>

          <Card className="border-outline-variant bg-card order-3 lg:order-none">
            <CardHeader className="border-outline-variant flex flex-row items-center justify-between gap-2 border-b pb-3">
              <CardTitle className="text-base">Keranjang</CardTitle>
              <span className="text-on-surface-variant text-xs tabular-nums">
                {totalKg > 0 ? `${totalKgLabel} kg` : 'Kosong'}
              </span>
            </CardHeader>
            <CardContent className="p-0">
              {variantMassWarnings.length > 0 ? (
                <div className="border-destructive/30 bg-destructive/5 text-destructive space-y-1 border-b px-4 py-2 text-xs">
                  {variantMassWarnings.map((w) => (
                    <p key={w.name}>
                      Stok utama «{w.name}» tidak cukup: keranjang{' '}
                      {formatProductMassKgFromGrams(w.cartG, 3)} kg, tersedia{' '}
                      {formatProductMassKgFromGrams(w.availableG, 3)} kg.
                    </p>
                  ))}
                </div>
              ) : null}
              {cart.length === 0 ? (
                <p className="text-on-surface-variant px-4 py-10 text-center text-sm">
                  Belum ada item. Ketuk produk di katalog untuk menambah.
                </p>
              ) : (
                <ul className="divide-outline-variant divide-y">
                  {cart.map((it) => {
                    const key = it.uid
                    const freeTypes = freePackagingTypes(cart, it.product_packaging, key)
                    const pkg = packagingById.get(it.product_packaging)
                    const massNum = parseDecimalLike(it.massKg) || 0
                    const isCustom = canSetCustomPrice && it.unit_price_per_kg_idr.trim() !== ''
                    const expanded =
                      canSetCustomPrice &&
                      (expandedCustom.has(key) || isCustom)
                    const unitKg = massKgOf(pkg)
                    const qtyEq = packageQtyFromKg(massNum, unitKg)
                    const pricePerKg = isCustom
                      ? Number(it.unit_price_per_kg_idr) || 0
                      : pkg?.price_per_kg_idr ?? 0
                    return (
                      <li key={key} className="space-y-2 px-4 py-3">
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <p className="text-on-surface truncate text-sm font-medium">
                              {pkg
                                ? `${pkg.product_variant_name} · ${packagingLabelWithMass(pkg.label, pkg.net_mass_kg)}`
                                : `#${it.product_packaging}`}
                            </p>
                            <p className="text-on-surface-variant text-xs leading-relaxed">
                              {formatOneKemasanMass(pkg?.net_mass_kg)}
                              {Number.isFinite(qtyEq) && qtyEq > 0
                                ? ` · setara ${formatDecimalId(qtyEq)} kemasan`
                                : ''}
                            </p>
                            <p className="text-on-surface-variant text-xs tabular-nums">
                              {formatIdr(pricePerKg)} / kg
                              {isCustom ? ' · khusus' : ''}
                            </p>
                          </div>
                          <button
                            type="button"
                            onClick={() => removeItem(key)}
                            disabled={pending}
                            className="text-on-surface-variant hover:text-destructive shrink-0 rounded-md p-1"
                            aria-label="Hapus item"
                          >
                            <Trash2 className="size-4" />
                          </button>
                        </div>
                        <div
                          role="radiogroup"
                          aria-label="Jenis kemasan"
                          className="border-outline-variant inline-flex rounded-lg border p-0.5"
                        >
                          {PACKAGING_TYPES.map((t) => {
                            const active = it.packaging_type === t
                            const taken = !active && !freeTypes.includes(t)
                            return (
                              <button
                                key={t}
                                type="button"
                                role="radio"
                                aria-checked={active}
                                onClick={() => setLinePackagingType(key, t)}
                                disabled={pending || taken}
                                title={taken ? 'Sudah dipakai baris lain untuk kemasan ini' : undefined}
                                className={cn(
                                  'rounded-md px-2.5 py-1 text-xs font-medium transition',
                                  active
                                    ? 'bg-primary text-primary-foreground'
                                    : 'text-on-surface-variant hover:bg-surface-container-low',
                                  taken && 'cursor-not-allowed opacity-40 hover:bg-transparent'
                                )}
                              >
                                {PACKAGING_TYPE_LABEL[t]}
                              </button>
                            )
                          })}
                        </div>
                        <div className="flex items-center justify-between gap-2">
                          <div className="border-outline-variant flex items-center rounded-lg border">
                            <button
                              type="button"
                              onClick={() => stepMassKg(key, -1)}
                              disabled={pending}
                              className="text-on-surface-variant hover:bg-surface-container-low flex size-8 items-center justify-center rounded-l-lg"
                              aria-label="Kurangi satu kemasan"
                            >
                              <Minus className="size-4" />
                            </button>
                            <div className="flex min-w-[5.5rem] items-center justify-center gap-1">
                              <input
                                type="text"
                                inputMode="decimal"
                                value={it.massKg}
                                ref={(el) => {
                                  if (el && focusUid === key) {
                                    el.focus()
                                    el.select()
                                    setFocusUid(null)
                                  }
                                }}
                                onChange={(e) => setMassKg(key, e.target.value)}
                                disabled={pending}
                                className="w-14 bg-transparent text-center text-sm tabular-nums outline-none"
                                aria-label="Berat kilogram"
                              />
                              <span className="text-on-surface-variant text-xs">kg</span>
                            </div>
                            <button
                              type="button"
                              onClick={() => stepMassKg(key, 1)}
                              disabled={pending}
                              className="text-on-surface-variant hover:bg-surface-container-low flex size-8 items-center justify-center rounded-r-lg"
                              aria-label="Tambah satu kemasan"
                            >
                              <Plus className="size-4" />
                            </button>
                          </div>
                          <span className="text-on-surface text-sm font-semibold tabular-nums">
                            {formatIdr(lineTotalFor(it))}
                          </span>
                        </div>
                        {canSetCustomPrice ? (
                          expanded ? (
                            <div className="grid gap-1">
                              <Label className="text-on-surface-variant text-[11px]">
                                Harga khusus per kg (IDR)
                              </Label>
                              <CurrencyInput
                                value={it.unit_price_per_kg_idr}
                                onChange={(v) => setCustomPerKg(key, v)}
                                disabled={pending}
                                placeholder="Auto (harga produk)"
                                className="border-outline-variant h-8"
                              />
                            </div>
                          ) : (
                            <button
                              type="button"
                              onClick={() => toggleCustom(key)}
                              disabled={pending}
                              className="text-primary text-[11px] font-medium"
                            >
                              + Harga khusus
                            </button>
                          )
                        ) : null}
                      </li>
                    )
                  })}
                </ul>
              )}
            </CardContent>
          </Card>

          <Card className="border-outline-variant bg-card order-4 lg:order-none">
            <CardContent className="space-y-3 p-4">
              {lockNotaDetails ? (
                <div className="grid gap-2 text-sm">
                  <div>
                    <Label htmlFor="so-inv" className="text-on-surface-variant text-xs font-normal">
                      Nomor faktur
                    </Label>
                    <Input
                      id="so-inv"
                      value={invoiceNumber}
                      onChange={(e) => setInvoiceNumber(e.target.value)}
                      disabled={pending}
                      className="border-outline-variant mt-1 h-9 font-mono"
                      placeholder={"Nomor faktur"}
                    />
                  </div>
                  <div>
                    <p className="text-on-surface-variant text-xs">Tanggal faktur</p>
                    <p className="text-on-surface font-medium">{invoiceDate || '—'}</p>
                  </div>
                  <div>
                    <p className="text-on-surface-variant text-xs">Catatan</p>
                    <p className="text-on-surface whitespace-pre-wrap">{notes.trim() || '—'}</p>
                  </div>
                </div>
              ) : (
                <>
              <div className="grid gap-1.5">
                <Label htmlFor="so-notes" className="text-xs">
                  Catatan pesanan
                </Label>
                <textarea
                  id="so-notes"
                  value={notes}
                  onChange={(e) => setNotes(e.target.value.toUpperCase())}
                  disabled={pending}
                  rows={3}
                  placeholder="Catatan untuk pesanan ini (opsional)…"
                  className={cn(
                    'border-outline-variant bg-field placeholder:text-muted-foreground min-h-[72px] w-full rounded-lg border px-3 py-2 text-sm uppercase outline-none',
                    'focus-visible:border-ring focus-visible:ring-ring/30 focus-visible:ring-[3px]'
                  )}
                />
              </div>

              {isSalesStaff ? (
                <div className="grid gap-2 text-sm">
                  <p className="text-on-surface text-sm font-medium">Detail faktur</p>
                  <div>
                    <Label htmlFor="so-inv" className="text-on-surface-variant text-xs font-normal">
                      Nomor faktur
                    </Label>
                    <Input
                      id="so-inv"
                      value={invoiceNumber}
                      onChange={(e) => setInvoiceNumber(e.target.value)}
                      disabled={pending}
                      className="border-outline-variant mt-1 h-9 font-mono"
                      placeholder={`Otomatis ${previewInvoiceNumber}`}
                    />
                  </div>
                  <div>
                    <p className="text-on-surface-variant text-xs">Tanggal faktur</p>
                    <p className="text-on-surface font-medium">{invoiceDate || '—'}</p>
                  </div>
                </div>
              ) : (
                <>
                  <button
                    type="button"
                    onClick={() => setFakturOpen((v) => !v)}
                    className="text-on-surface flex w-full items-center justify-between text-sm font-medium"
                  >
                    Detail faktur
                    <ChevronDown
                      className={cn('size-4 transition', fakturOpen && 'rotate-180')}
                    />
                  </button>
                  {fakturOpen ? (
                    <div className="grid gap-3">
                      <div className="grid gap-1.5">
                        <Label htmlFor="so-inv" className="text-xs">
                          Nomor faktur
                        </Label>
                        <Input
                          id="so-inv"
                          value={invoiceNumber}
                          onChange={(e) => setInvoiceNumber(e.target.value)}
                          disabled={pending}
                          className="border-outline-variant font-mono"
                          placeholder={`Otomatis ${previewInvoiceNumber}`}
                        />
                      </div>
                      <div className="grid gap-1.5">
                        <Label htmlFor="so-inv-date" className="text-xs">
                          Tanggal faktur
                        </Label>
                        <DatePickerInput
                          id="so-inv-date"
                          value={invoiceDate}
                          onChange={setInvoiceDate}
                          disabled={pending}
                        />
                      </div>
                    </div>
                  ) : null}
                </>
              )}
                </>
              )}

              <div className="border-outline-variant flex items-center justify-between border-t pt-3 text-sm">
                <span className="text-on-surface-variant">Total berat</span>
                <span className="text-on-surface font-medium tabular-nums">{totalKgLabel} kg</span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-on-surface-variant text-sm">Total</span>
                <span className="text-on-surface font-heading text-xl font-semibold tabular-nums">
                  {formatIdr(grandTotal)}
                </span>
              </div>

              <div className="hidden gap-2 lg:flex">
                <Button
                  type="button"
                  variant="outline"
                  onClick={onCancel}
                  disabled={pending}
                  className="flex-1"
                >
                  Batal
                </Button>
                <Button
                  type="button"
                  onClick={() => void handleSubmit()}
                  disabled={pending || customersQuery.isLoading || packagingQuery.isLoading}
                  className="flex-[2]"
                >
                  {pending ? 'Menyimpan…' : 'Simpan pesanan'}
                </Button>
              </div>
            </CardContent>
          </Card>
        </div>
      </div>

      {/* Mobile sticky checkout bar */}
      <div className="border-outline-variant bg-card fixed inset-x-0 bottom-0 z-30 flex items-center gap-3 border-t p-3 lg:hidden">
        <div className="min-w-0 flex-1">
          <p className="text-on-surface-variant text-xs">
            {totalKg > 0 ? `${totalKgLabel} kg` : 'Keranjang kosong'}
          </p>
          <p className="text-on-surface font-semibold tabular-nums">{formatIdr(grandTotal)}</p>
        </div>
        <Button
          type="button"
          onClick={() => void handleSubmit()}
          disabled={pending || customersQuery.isLoading || packagingQuery.isLoading}
          className="shrink-0"
        >
          {pending ? 'Menyimpan…' : 'Simpan'}
        </Button>
      </div>

      <Dialog open={customerModalOpen} onOpenChange={setCustomerModalOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Tambah pelanggan baru</DialogTitle>
            <DialogDescription>
              Tambah pelanggan langsung dari form penjualan, lalu pilih otomatis.
            </DialogDescription>
          </DialogHeader>
          <form className="space-y-3" onSubmit={handleCreateCustomerFromModal}>
            <div className="grid gap-1.5">
              <Label htmlFor="quick-customer-name">
                Nama pelanggan
                <RequiredAsterisk />
              </Label>
              <Input
                id="quick-customer-name"
                value={newCustomerName}
                onChange={(e) => setNewCustomerName(e.target.value)}
                disabled={createCustomerMut.isPending}
              />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="quick-customer-phone">Telepon</Label>
              <RegionalPhoneInput
                id="quick-customer-phone"
                value={newCustomerPhone}
                onChange={setNewCustomerPhone}
                disabled={createCustomerMut.isPending}
              />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="quick-customer-wilayah">Wilayah</Label>
              <Select
                value={newCustomerWilayahId}
                onValueChange={setNewCustomerWilayahId}
                disabled={createCustomerMut.isPending || wilayahQuery.isLoading}
              >
                <SelectTrigger id="quick-customer-wilayah">
                  <SelectValue placeholder="Pilih wilayah" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="__none">Tanpa wilayah</SelectItem>
                  {(wilayahQuery.data?.results ?? []).map((w) => (
                    <SelectItem key={w.id} value={String(w.id)}>
                      {w.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="quick-customer-address">
                Alamat
                <RequiredAsterisk />
              </Label>
              <textarea
                id="quick-customer-address"
                value={newCustomerAddress}
                onChange={(e) => setNewCustomerAddress(e.target.value.toUpperCase())}
                disabled={createCustomerMut.isPending}
                rows={3}
                className={cn(
                  'border-outline-variant bg-field min-h-[72px] w-full rounded-lg border px-3 py-2 text-sm uppercase outline-none',
                  'focus-visible:border-ring focus-visible:ring-ring/30 focus-visible:ring-[3px]'
                )}
              />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="quick-customer-notes">Catatan</Label>
              <Input
                id="quick-customer-notes"
                value={newCustomerNotes}
                onChange={(e) => setNewCustomerNotes(e.target.value)}
                disabled={createCustomerMut.isPending}
              />
            </div>
            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                onClick={() => setCustomerModalOpen(false)}
                disabled={createCustomerMut.isPending}
              >
                Batal
              </Button>
              <Button type="submit" disabled={createCustomerMut.isPending}>
                {createCustomerMut.isPending ? 'Menyimpan…' : 'Simpan pelanggan'}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </>
  )
}

function SalesOrderEditGate({
  orderId,
  onCancel,
  onSaved,
}: {
  orderId: number
  onCancel: () => void
  onSaved: (id: number) => void
}) {
  const { data: existing, isLoading } = useSalesOrderQuery(orderId)

  if (isLoading) {
    return <p className="text-on-surface-variant text-sm">Memuat order…</p>
  }

  if (!existing) {
    return <p className="text-destructive text-sm">Order tidak ditemukan.</p>
  }

  if (!canEditOrderLines(existing.status)) {
    return (
      <p className="text-destructive text-sm">
        Order dengan status ini tidak dapat diubah lewat formulir.{' '}
        <PageBackLink
          variant="inline"
          fallback={`/admin/pesanan/penjualan/${orderId}`}
        >
          Kembali ke detail
        </PageBackLink>
      </p>
    )
  }

  return (
    <SalesOrderFormInner
      key={existing.id}
      mode="edit"
      orderId={orderId}
      initial={existing}
      onCancel={onCancel}
      onSaved={onSaved}
    />
  )
}

type Props = {
  mode: 'create' | 'edit'
  orderId?: number
  onCancel: () => void
  onSaved: (id: number) => void
}

export function SalesOrderForm({ mode, orderId, onCancel, onSaved }: Props) {
  if (mode === 'create') {
    return (
      <SalesOrderFormInner mode="create" initial={null} onCancel={onCancel} onSaved={onSaved} />
    )
  }

  if (!orderId) {
    return <p className="text-destructive text-sm">ID order tidak valid.</p>
  }

  return <SalesOrderEditGate orderId={orderId} onCancel={onCancel} onSaved={onSaved} />
}
