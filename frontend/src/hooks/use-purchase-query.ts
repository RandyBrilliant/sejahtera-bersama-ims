import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'

import {
  cancelPurchaseInOrder,
  cancelSalesOrder,
  createCustomer,
  createCustomerProductPrice,
  createPurchaseInOrder,
  createSalesOrder,
  createWilayah,
  deleteCustomer,
  deleteCustomerProductPrice,
  deletePurchaseInOrder,
  deleteSalesOrder,
  deleteWilayah,
  downloadSalesInvoicePdf,
  downloadSalesReceiptPdf,
  fetchCustomer,
  fetchCustomerProductPrices,
  fetchCustomers,
  fetchHppProfitReport,
  fetchPurchaseInOrder,
  fetchPurchaseInOrders,
  fetchSalesOrder,
  fetchSalesOrders,
  fetchWilayah,
  setSalesOrderPrepared,
  updateCustomer,
  updateCustomerProductPrice,
  updatePurchaseInOrder,
  updateSalesOrder,
  uploadPurchaseInPaymentProof,
  uploadSalesPaymentProof,
  updateWilayah,
  verifyPurchaseInOrder,
  verifySalesOrder,
  commitSalesOrderStock,
} from '@/api/purchase'
import { inventoryKeys } from '@/hooks/use-inventory-query'
import type { SalesReceiptMode } from '@/api/purchase'
import type {
  CustomerProductPriceCreateInput,
  CustomerProductPricesListParams,
  CustomerProductPriceUpdateInput,
  CustomerUpdateInput,
  CustomersListParams,
  PurchaseInOrderCreateInput,
  PurchaseInOrderUpdateInput,
  PurchaseInOrdersListParams,
  SalesOrderCreateInput,
  SalesOrdersListParams,
  SalesOrderUpdateInput,
} from '@/types/purchase'

export const purchaseKeys = {
  all: ['purchase'] as const,
  customers: () => [...purchaseKeys.all, 'customers'] as const,
  customerList: (params: CustomersListParams) =>
    [...purchaseKeys.customers(), 'list', params] as const,
  customerDetail: (id: number) => [...purchaseKeys.customers(), 'detail', id] as const,
  wilayah: () => [...purchaseKeys.all, 'wilayah'] as const,
  wilayahList: (params: { page?: number; page_size?: number; search?: string; ordering?: string }) =>
    [...purchaseKeys.wilayah(), 'list', params] as const,
  purchaseIn: () => [...purchaseKeys.all, 'purchase-in'] as const,
  purchaseInList: (params: PurchaseInOrdersListParams) =>
    [...purchaseKeys.purchaseIn(), 'list', params] as const,
  purchaseInDetail: (id: number) => [...purchaseKeys.purchaseIn(), 'detail', id] as const,
  salesOrders: () => [...purchaseKeys.all, 'sales-orders'] as const,
  salesOrderList: (params: SalesOrdersListParams) =>
    [...purchaseKeys.salesOrders(), 'list', params] as const,
  salesOrderDetail: (id: number) =>
    [...purchaseKeys.salesOrders(), 'detail', id] as const,
  customerProductPrices: () => [...purchaseKeys.all, 'customer-product-prices'] as const,
  customerProductPriceList: (params: CustomerProductPricesListParams) =>
    [...purchaseKeys.customerProductPrices(), 'list', params] as const,
  revenueReport: (startDate: string, endDate: string) =>
    [...purchaseKeys.all, 'revenue-report', startDate, endDate] as const,
  hppReport: (startDate: string, endDate: string) =>
    [...purchaseKeys.all, 'hpp-report', startDate, endDate] as const,
}

/** Laporan HPP & laba (khusus pemilik). */
export function useHppProfitReportQuery(
  startDate: string,
  endDate: string,
  enabled: boolean
) {
  return useQuery({
    queryKey: purchaseKeys.hppReport(startDate, endDate),
    queryFn: () => fetchHppProfitReport(startDate, endDate),
    enabled,
    staleTime: 60_000,
  })
}

function invalidatePurchaseQueries(qc: ReturnType<typeof useQueryClient>) {
  void qc.invalidateQueries({ queryKey: purchaseKeys.all })
}

export function useCustomersQuery(params: CustomersListParams) {
  return useQuery({
    queryKey: purchaseKeys.customerList(params),
    queryFn: () => fetchCustomers(params),
    placeholderData: keepPreviousData,
  })
}

export function useCustomerQuery(id: number | null, enabled = true) {
  return useQuery({
    queryKey: purchaseKeys.customerDetail(id ?? 0),
    queryFn: () => fetchCustomer(id!),
    enabled: enabled && id != null && id > 0,
  })
}

function invalidateCustomerQueries(qc: ReturnType<typeof useQueryClient>) {
  void qc.invalidateQueries({ queryKey: purchaseKeys.customers() })
}

export function useCreateCustomerMutation() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: createCustomer,
    onSuccess: () => invalidateCustomerQueries(qc),
  })
}

function invalidateWilayahQueries(qc: ReturnType<typeof useQueryClient>) {
  void qc.invalidateQueries({ queryKey: purchaseKeys.wilayah() })
}

export function useWilayahQuery(params: { page?: number; page_size?: number; search?: string; ordering?: string }) {
  return useQuery({
    queryKey: purchaseKeys.wilayahList(params),
    queryFn: () => fetchWilayah(params),
    placeholderData: keepPreviousData,
  })
}

export function useCreateWilayahMutation() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: createWilayah,
    onSuccess: () => {
      invalidateWilayahQueries(qc)
      invalidateCustomerQueries(qc)
    },
  })
}

export function useDeleteWilayahMutation() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: deleteWilayah,
    onSuccess: () => {
      invalidateWilayahQueries(qc)
      invalidateCustomerQueries(qc)
    },
  })
}

export function useUpdateWilayahMutation(id: number) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (input: Partial<{ name: string; is_active: boolean }>) =>
      updateWilayah(id, input),
    onSuccess: () => {
      invalidateWilayahQueries(qc)
      invalidateCustomerQueries(qc)
    },
  })
}

export function useUpdateCustomerMutation(id: number) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (input: CustomerUpdateInput) => updateCustomer(id, input),
    onSuccess: (data) => {
      invalidateCustomerQueries(qc)
      void qc.invalidateQueries({ queryKey: purchaseKeys.customerDetail(data.id) })
    },
  })
}

export function useDeleteCustomerMutation() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: deleteCustomer,
    onSuccess: () => invalidateCustomerQueries(qc),
  })
}

export function usePurchaseInOrdersQuery(params: PurchaseInOrdersListParams) {
  return useQuery({
    queryKey: purchaseKeys.purchaseInList(params),
    queryFn: () => fetchPurchaseInOrders(params),
    placeholderData: keepPreviousData,
  })
}

export function usePurchaseInOrderQuery(id: number | null, enabled = true) {
  return useQuery({
    queryKey: purchaseKeys.purchaseInDetail(id ?? 0),
    queryFn: () => fetchPurchaseInOrder(id!),
    enabled: enabled && id != null && id > 0,
  })
}

export function useSalesOrdersQuery(params: SalesOrdersListParams, enabled = true) {
  return useQuery({
    queryKey: purchaseKeys.salesOrderList(params),
    queryFn: () => fetchSalesOrders(params),
    placeholderData: keepPreviousData,
    enabled,
  })
}

export function useSalesOrderQuery(id: number | null, enabled = true) {
  return useQuery({
    queryKey: purchaseKeys.salesOrderDetail(id ?? 0),
    queryFn: () => fetchSalesOrder(id!),
    enabled: enabled && id != null && id > 0,
  })
}

export function useCreatePurchaseInOrderMutation() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (input: PurchaseInOrderCreateInput) => createPurchaseInOrder(input),
    onSuccess: () => invalidatePurchaseQueries(qc),
  })
}

export function useUpdatePurchaseInOrderMutation(id: number) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (input: PurchaseInOrderUpdateInput) =>
      updatePurchaseInOrder(id, input),
    onSuccess: () => {
      invalidatePurchaseQueries(qc)
      void qc.invalidateQueries({ queryKey: purchaseKeys.purchaseInDetail(id) })
    },
  })
}

export function useDeletePurchaseInOrderMutation() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (orderId: number) => deletePurchaseInOrder(orderId),
    onSuccess: () => invalidatePurchaseQueries(qc),
  })
}

export function useUploadPurchasePaymentProofMutation(id: number) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (file: File) => uploadPurchaseInPaymentProof(id, file),
    onSuccess: () => {
      invalidatePurchaseQueries(qc)
      void qc.invalidateQueries({ queryKey: purchaseKeys.purchaseInDetail(id) })
    },
  })
}

export function useVerifyPurchaseInOrderMutation(id: number) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => verifyPurchaseInOrder(id),
    onSuccess: () => {
      invalidatePurchaseQueries(qc)
      void qc.invalidateQueries({ queryKey: purchaseKeys.purchaseInDetail(id) })
    },
  })
}

export function useCancelPurchaseInOrderMutation(id: number) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => cancelPurchaseInOrder(id),
    onSuccess: () => {
      invalidatePurchaseQueries(qc)
      void qc.invalidateQueries({ queryKey: purchaseKeys.purchaseInDetail(id) })
    },
  })
}

export function useCreateSalesOrderMutation() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (input: SalesOrderCreateInput) => createSalesOrder(input),
    onSuccess: () => invalidatePurchaseQueries(qc),
  })
}

export function useUpdateSalesOrderMutation(id: number) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (input: SalesOrderUpdateInput) => updateSalesOrder(id, input),
    onSuccess: () => {
      invalidatePurchaseQueries(qc)
      void qc.invalidateQueries({ queryKey: purchaseKeys.salesOrderDetail(id) })
    },
  })
}

export function useDeleteSalesOrderMutation() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (orderId: number) => deleteSalesOrder(orderId),
    onSuccess: () => invalidatePurchaseQueries(qc),
  })
}

export function useUploadSalesPaymentProofMutation(id: number) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (file: File) => uploadSalesPaymentProof(id, file),
    onSuccess: () => {
      invalidatePurchaseQueries(qc)
      void qc.invalidateQueries({ queryKey: purchaseKeys.salesOrderDetail(id) })
    },
  })
}

export function useVerifySalesOrderMutation(id: number) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => verifySalesOrder(id),
    onSuccess: () => {
      invalidatePurchaseQueries(qc)
      void qc.invalidateQueries({ queryKey: purchaseKeys.salesOrderDetail(id) })
    },
  })
}

/** Row-level upload (order id passed at call time) for use in list tables. */
export function useUploadSalesPaymentProofByIdMutation() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ orderId, file }: { orderId: number; file: File }) =>
      uploadSalesPaymentProof(orderId, file),
    onSuccess: (_data, vars) => {
      invalidatePurchaseQueries(qc)
      void qc.invalidateQueries({ queryKey: purchaseKeys.salesOrderDetail(vars.orderId) })
    },
  })
}

/** Row-level verify (order id passed at call time) for use in list tables. */
export function useVerifySalesOrderByIdMutation() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (orderId: number) => verifySalesOrder(orderId),
    onSuccess: (_data, orderId) => {
      invalidatePurchaseQueries(qc)
      void qc.invalidateQueries({ queryKey: purchaseKeys.salesOrderDetail(orderId) })
    },
  })
}

export function useCommitSalesOrderStockMutation() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (orderId: number) => commitSalesOrderStock(orderId),
    onSuccess: () => {
      invalidatePurchaseQueries(qc)
      void qc.invalidateQueries({ queryKey: inventoryKeys.all })
    },
  })
}

/** Row-level packing checklist toggle for list tables. */
export function useSetSalesOrderPreparedMutation() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ orderId, prepared }: { orderId: number; prepared: boolean }) =>
      setSalesOrderPrepared(orderId, prepared),
    onSuccess: (_data, vars) => {
      invalidatePurchaseQueries(qc)
      void qc.invalidateQueries({ queryKey: purchaseKeys.salesOrderDetail(vars.orderId) })
    },
  })
}

export function useCancelSalesOrderMutation(id: number) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => cancelSalesOrder(id),
    onSuccess: () => {
      invalidatePurchaseQueries(qc)
      void qc.invalidateQueries({ queryKey: purchaseKeys.salesOrderDetail(id) })
    },
  })
}

export function useSalesInvoicePdfMutation() {
  return useMutation({
    mutationFn: (orderId: number) => downloadSalesInvoicePdf(orderId),
  })
}

export function useSalesReceiptPdfMutation() {
  return useMutation({
    mutationFn: ({ orderId, mode }: { orderId: number; mode: SalesReceiptMode }) =>
      downloadSalesReceiptPdf(orderId, mode),
  })
}

function invalidateCustomerProductPriceQueries(qc: ReturnType<typeof useQueryClient>) {
  void qc.invalidateQueries({ queryKey: purchaseKeys.customerProductPrices() })
}

export function useCustomerProductPricesQuery(params: CustomerProductPricesListParams) {
  return useQuery({
    queryKey: purchaseKeys.customerProductPriceList(params),
    queryFn: () => fetchCustomerProductPrices(params),
    placeholderData: keepPreviousData,
  })
}

export function useCreateCustomerProductPriceMutation() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (input: CustomerProductPriceCreateInput) => createCustomerProductPrice(input),
    onSuccess: () => invalidateCustomerProductPriceQueries(qc),
  })
}

export function useUpdateCustomerProductPriceMutation() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, body }: { id: number; body: CustomerProductPriceUpdateInput }) =>
      updateCustomerProductPrice(id, body),
    onSuccess: () => invalidateCustomerProductPriceQueries(qc),
  })
}

export function useDeleteCustomerProductPriceMutation() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => deleteCustomerProductPrice(id),
    onSuccess: () => invalidateCustomerProductPriceQueries(qc),
  })
}
