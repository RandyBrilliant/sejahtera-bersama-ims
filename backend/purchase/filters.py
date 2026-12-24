from django.db.models import Q
from django_filters import rest_framework as filters
from rest_framework.filters import OrderingFilter

from .models import (
    OPEN_ORDER_STATUSES,
    Customer,
    CustomerProductPrice,
    PurchaseInOrder,
    SalesOrder,
)


class CustomerFilter(filters.FilterSet):
    class Meta:
        model = Customer
        fields = {
            "is_active": ["exact"],
            "wilayah": ["exact"],
            "name": ["icontains"],
            "phone": ["icontains"],
            "address": ["icontains"],
        }


class CustomerProductPriceFilter(filters.FilterSet):
    class Meta:
        model = CustomerProductPrice
        fields = {
            "customer": ["exact"],
            "product_packaging": ["exact"],
            "is_active": ["exact"],
        }


class PurchaseInOrderFilter(filters.FilterSet):
    start_date = filters.DateFilter(method="filter_start_date")
    end_date = filters.DateFilter(method="filter_end_date")

    def filter_start_date(self, queryset, _name, value):
        return queryset.filter(created_at__date__gte=value)

    def filter_end_date(self, queryset, _name, value):
        return queryset.filter(created_at__date__lte=value)

    class Meta:
        model = PurchaseInOrder
        fields = {
            "status": ["exact"],
            "order_code": ["exact", "icontains"],
            "invoice_number": ["icontains"],
            "created_by": ["exact"],
        }


class SalesOrderFilter(filters.FilterSet):
    # Open orders whose goods were never taken out of stok utama.
    stock_pending = filters.BooleanFilter(method="filter_stock_pending")
    start_date = filters.DateFilter(method="filter_start_date")
    end_date = filters.DateFilter(method="filter_end_date")

    def filter_start_date(self, queryset, _name, value):
        return queryset.filter(created_at__date__gte=value)

    def filter_end_date(self, queryset, _name, value):
        return queryset.filter(created_at__date__lte=value)

    def filter_stock_pending(self, queryset, _name, value):
        pending = Q(stock_committed_at__isnull=True, status__in=OPEN_ORDER_STATUSES)
        return queryset.filter(pending if value else ~pending)

    class Meta:
        model = SalesOrder
        fields = {
            "status": ["exact"],
            "customer": ["exact"],
            "order_code": ["exact", "icontains"],
            "invoice_number": ["icontains"],
            "created_by": ["exact"],
        }


class OrderListOrderingFilter(OrderingFilter):
    """Orders sharing the sorted value (e.g. the same transaction date) stay newest-created first."""

    def get_ordering(self, request, queryset, view):
        ordering = list(super().get_ordering(request, queryset, view) or [])
        for tie_break in ("-created_at", "-id"):
            if tie_break.lstrip("-") not in {f.lstrip("-") for f in ordering}:
                ordering.append(tie_break)
        return ordering
