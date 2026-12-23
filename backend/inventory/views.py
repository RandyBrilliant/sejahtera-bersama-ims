from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import Case, DecimalField, ExpressionWrapper, F, IntegerField, Sum, Value, When
from django.db.models.functions import Cast, Coalesce
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.filters import OrderingFilter
from rest_framework.response import Response
from rest_framework.views import APIView

from account.api_responses import ApiCode, error_response, success_response
from account.filters import PhraseSearchFilter
from account.pagination import StandardResultsSetPagination
from account.permissions import (
    IngredientInventoryAccess,
    IngredientStockMovementAccess,
    InventoryAccess,
)

from .deletion import ingredient_in_use_detail, packaging_in_use_detail, product_in_use_detail
from .filters import (
    IngredientFilter,
    IngredientInventoryFilter,
    IngredientStockMovementFilter,
    ProductFilter,
    ProductionBatchFilter,
    ProductPackagingFilter,
    ProductStockMovementFilter,
)
from .models import (
    Ingredient,
    IngredientInventory,
    IngredientStockMovement,
    Product,
    ProductionBatch,
    ProductionIngredientUsage,
    ProductionPackagingOutput,
    ProductPackaging,
    ProductStockMovement,
    StockComponent,
    StockMovementType,
)
from .product_stock import (
    annotate_packaging_derived_remaining,
    grams_delta_from_mass_fields,
    product_financial_value_idr,
    tepung_mass_for_movement,
    weighted_moving_average,
)
from .serializers import (
    IngredientInventorySerializer,
    IngredientSerializer,
    IngredientStockMovementSerializer,
    ProductionBatchSerializer,
    ProductPackagingSerializer,
    ProductSerializer,
    ProductStockMovementSerializer,
)
from .summary import get_inventory_summary_cached, invalidate_inventory_summary_cache


def _decimal_zero(max_digits: int = 12, decimal_places: int = 3) -> Value:
    """Coalesce default compatible with DecimalField aggregates (avoid int/decimal mix)."""
    return Value(Decimal("0"), output_field=DecimalField(max_digits=max_digits, decimal_places=decimal_places))


def _packaging_total_price_expr():
    """Harga total per kemasan: product price per kg × net mass (kg)."""
    price_dec = Cast(
        F("product_packaging__product__price_per_kg_idr"),
        DecimalField(max_digits=14, decimal_places=0),
    )
    net_mass = Cast(
        F("product_packaging__net_mass_kg"),
        DecimalField(max_digits=14, decimal_places=6),
    )
    return ExpressionWrapper(
        price_dec * net_mass,
        output_field=DecimalField(max_digits=24, decimal_places=6),
    )


def _row_total_price_idr(row) -> int:
    """Harga total per kemasan for a recap ``.values()`` row (price/kg × net mass)."""
    price_per_kg = row.get("product_packaging__product__price_per_kg_idr") or 0
    net_mass = row.get("product_packaging__net_mass_kg") or Decimal("0")
    total = Decimal(price_per_kg) * Decimal(str(net_mass))
    return int(total.quantize(Decimal("1")))


def _estimated_packaging_line_value():
    """(produced + bonus) × harga total per kemasan (price/kg × net mass)."""
    qty_plus_bonus = F("quantity_produced") + F("bonus_quantity")
    return ExpressionWrapper(
        qty_plus_bonus * _packaging_total_price_expr(),
        output_field=DecimalField(max_digits=24, decimal_places=3),
    )


_DECIMAL_QTY12 = DecimalField(max_digits=12, decimal_places=3)
# Default untuk Coalesce pada Sum field Decimal — Value(0) memicu FieldError mixed Decimal/Integer (Django 6).
ZERO_QTY12 = _decimal_zero(12, 3)
PACKAGING_OUTPUT_SUM = ExpressionWrapper(
    F("quantity_produced") + F("bonus_quantity"),
    output_field=_DECIMAL_QTY12,
)


class AuditTrailMixin:
    """Populate created_by/updated_by fields from request user."""

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user, updated_by=self.request.user)

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)


class InventorySummaryCacheMixin:
    def _touch_inventory_summary_cache(self) -> None:
        invalidate_inventory_summary_cache()


class InventoryWriteMixin(InventorySummaryCacheMixin, AuditTrailMixin):
    def perform_create(self, serializer):
        super().perform_create(serializer)
        self._touch_inventory_summary_cache()

    def perform_update(self, serializer):
        super().perform_update(serializer)
        self._touch_inventory_summary_cache()

    def perform_destroy(self, instance):
        super().perform_destroy(instance)
        self._touch_inventory_summary_cache()


class ProductViewSet(InventoryWriteMixin, viewsets.ModelViewSet):
    serializer_class = ProductSerializer
    permission_classes = [InventoryAccess]
    pagination_class = StandardResultsSetPagination
    filterset_class = ProductFilter
    filter_backends = [DjangoFilterBackend, PhraseSearchFilter, OrderingFilter]
    search_fields = ["name", "variant_name"]
    ordering_fields = [
        "name",
        "variant_name",
        "price_per_kg_idr",
        "remaining_mass_grams",
        "is_active",
        "updated_at",
    ]
    ordering = ["variant_name"]

    def get_queryset(self):
        return Product.objects.select_related("created_by", "updated_by")

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        detail = product_in_use_detail(instance)
        if detail:
            return Response(
                error_response(detail=detail, code=ApiCode.IN_USE),
                status=status.HTTP_409_CONFLICT,
            )
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["get"], url_path="packaging-summary")
    def packaging_summary(self, request, pk=None):
        product = self.get_object()
        variants_qs = product.packaging_variants.all()
        data = {
            "total_packaging": variants_qs.count(),
            "active_packaging": variants_qs.filter(is_active=True).count(),
            "remaining_mass_grams": product.remaining_mass_grams,
            "stock_value_idr": product_financial_value_idr(product),
        }
        return Response(status=status.HTTP_200_OK, data=success_response(data=data))


class ProductPackagingViewSet(InventoryWriteMixin, viewsets.ModelViewSet):
    serializer_class = ProductPackagingSerializer
    permission_classes = [InventoryAccess]
    pagination_class = StandardResultsSetPagination
    filterset_class = ProductPackagingFilter
    filter_backends = [DjangoFilterBackend, PhraseSearchFilter, OrderingFilter]
    search_fields = ["label", "sku", "product__name", "product__variant_name"]
    ordering_fields = [
        "label",
        "net_mass_kg",
        "remaining_stock",
        "total_price_idr",
        "sku",
        "is_active",
    ]
    ordering = ["product__variant_name", "net_mass_kg"]

    def get_queryset(self):
        qs = ProductPackaging.objects.select_related("product", "created_by", "updated_by")
        qs = annotate_packaging_derived_remaining(qs)
        return qs.annotate(
            total_price_idr=ExpressionWrapper(
                F("product__price_per_kg_idr") * F("net_mass_kg"),
                output_field=DecimalField(max_digits=20, decimal_places=6),
            )
        )

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        detail = packaging_in_use_detail(instance)
        if detail:
            return Response(
                error_response(detail=detail, code=ApiCode.IN_USE),
                status=status.HTTP_409_CONFLICT,
            )
        return super().destroy(request, *args, **kwargs)


class IngredientViewSet(InventoryWriteMixin, viewsets.ModelViewSet):
    serializer_class = IngredientSerializer
    permission_classes = [IngredientInventoryAccess]
    pagination_class = StandardResultsSetPagination
    filterset_class = IngredientFilter
    filter_backends = [DjangoFilterBackend, PhraseSearchFilter, OrderingFilter]
    search_fields = ["name"]
    ordering_fields = ["name", "default_unit", "is_active"]
    ordering = ["name"]

    def get_queryset(self):
        return Ingredient.objects.select_related("created_by", "updated_by")

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        detail = ingredient_in_use_detail(instance)
        if detail:
            return Response(
                error_response(detail=detail, code=ApiCode.IN_USE),
                status=status.HTTP_409_CONFLICT,
            )
        return super().destroy(request, *args, **kwargs)


class IngredientInventoryViewSet(InventoryWriteMixin, viewsets.ModelViewSet):
    serializer_class = IngredientInventorySerializer
    permission_classes = [IngredientInventoryAccess]
    pagination_class = StandardResultsSetPagination
    filterset_class = IngredientInventoryFilter
    filter_backends = [DjangoFilterBackend, PhraseSearchFilter, OrderingFilter]
    search_fields = ["ingredient__name"]
    ordering_fields = [
        "ingredient__name",
        "remaining_stock",
        "minimum_stock",
        "is_below_minimum",
    ]
    ordering = ["ingredient__name"]

    def get_queryset(self):
        return IngredientInventory.objects.select_related(
            "ingredient",
            "created_by",
            "updated_by",
        ).annotate(
            is_below_minimum=Case(
                When(remaining_stock__lt=F("minimum_stock"), then=Value(1)),
                default=Value(0),
                output_field=IntegerField(),
            )
        )


class InventorySummaryView(APIView):
    permission_classes = [InventoryAccess]

    def get(self, request):
        payload = get_inventory_summary_cached()
        return Response(status=status.HTTP_200_OK, data=success_response(data=payload))


class DailyInventoryRecapView(APIView):
    permission_classes = [InventoryAccess]

    def get(self, request):
        raw_date = (request.query_params.get("date") or "").strip()
        if not raw_date:
            return Response(
                {"detail": "Query param 'date' wajib diisi (format: YYYY-MM-DD).", "code": "validation_error"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            recap_date = date.fromisoformat(raw_date)
        except ValueError:
            return Response(
                {"detail": "Format date tidak valid. Gunakan YYYY-MM-DD.", "code": "validation_error"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        ingredient_rows = list(
            ProductionIngredientUsage.objects.filter(batch__production_date=recap_date)
            .values(
                "ingredient_inventory",
                "ingredient_inventory__ingredient__name",
                "ingredient_inventory__ingredient__default_unit",
            )
            .annotate(total_used=Coalesce(Sum("quantity_used"), ZERO_QTY12))
            .order_by("ingredient_inventory__ingredient__name")
        )

        packaging_rows = list(
            ProductionPackagingOutput.objects.filter(batch__production_date=recap_date)
            .values(
                "product_packaging",
                "product_packaging__product__variant_name",
                "product_packaging__label",
                "product_packaging__product__price_per_kg_idr",
                "product_packaging__net_mass_kg",
            )
            .annotate(
                total_produced=Coalesce(Sum("quantity_produced"), ZERO_QTY12),
                total_bonus=Coalesce(Sum("bonus_quantity"), ZERO_QTY12),
                total_output=Coalesce(Sum(PACKAGING_OUTPUT_SUM), ZERO_QTY12),
                estimated_value_idr=Coalesce(
                    Sum(_estimated_packaging_line_value()),
                    _decimal_zero(24, 3),
                ),
            )
            .order_by("product_packaging__product__variant_name", "product_packaging__label")
        )

        ingredient_summary = ProductionIngredientUsage.objects.filter(batch__production_date=recap_date).aggregate(
            total_ingredients_used=Coalesce(Sum("quantity_used"), ZERO_QTY12),
        )
        packaging_summary = ProductionPackagingOutput.objects.filter(batch__production_date=recap_date).aggregate(
            total_packages_produced=Coalesce(Sum("quantity_produced"), ZERO_QTY12),
            total_bonus_packages=Coalesce(Sum("bonus_quantity"), ZERO_QTY12),
            total_packages_output=Coalesce(Sum(PACKAGING_OUTPUT_SUM), ZERO_QTY12),
            estimated_production_value_idr=Coalesce(
                Sum(_estimated_packaging_line_value()),
                _decimal_zero(24, 3),
            ),
        )

        payload = {
            "date": recap_date.isoformat(),
            "summary": {
                **ingredient_summary,
                **packaging_summary,
            },
            "ingredient_usage": [
                {
                    "ingredient_inventory": row["ingredient_inventory"],
                    "ingredient_name": row["ingredient_inventory__ingredient__name"],
                    "unit": row["ingredient_inventory__ingredient__default_unit"],
                    "total_used": row["total_used"],
                }
                for row in ingredient_rows
            ],
            "packaging_output": [
                {
                    "product_packaging": row["product_packaging"],
                    "variant_name": row["product_packaging__product__variant_name"],
                    "packaging_label": row["product_packaging__label"],
                    "total_price_idr": _row_total_price_idr(row),
                    "total_produced": row["total_produced"],
                    "total_bonus": row["total_bonus"],
                    "total_output": row["total_output"],
                    "estimated_value_idr": row["estimated_value_idr"],
                }
                for row in packaging_rows
            ],
        }
        return Response(status=status.HTTP_200_OK, data=success_response(data=payload))


class RangeInventoryRecapView(APIView):
    permission_classes = [InventoryAccess]

    def get(self, request):
        raw_start = (request.query_params.get("start_date") or "").strip()
        raw_end = (request.query_params.get("end_date") or "").strip()

        if not raw_start or not raw_end:
            return Response(
                {
                    "detail": "Query param 'start_date' dan 'end_date' wajib diisi (format: YYYY-MM-DD).",
                    "code": "validation_error",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            start_date = date.fromisoformat(raw_start)
            end_date = date.fromisoformat(raw_end)
        except ValueError:
            return Response(
                {"detail": "Format tanggal tidak valid. Gunakan YYYY-MM-DD.", "code": "validation_error"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if start_date > end_date:
            return Response(
                {"detail": "start_date tidak boleh lebih besar dari end_date.", "code": "validation_error"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        ingredient_base_qs = ProductionIngredientUsage.objects.filter(
            batch__production_date__gte=start_date,
            batch__production_date__lte=end_date,
        )
        packaging_base_qs = ProductionPackagingOutput.objects.filter(
            batch__production_date__gte=start_date,
            batch__production_date__lte=end_date,
        )

        ingredient_rows = list(
            ingredient_base_qs.values(
                "ingredient_inventory",
                "ingredient_inventory__ingredient__name",
                "ingredient_inventory__ingredient__default_unit",
            )
            .annotate(total_used=Coalesce(Sum("quantity_used"), ZERO_QTY12))
            .order_by("ingredient_inventory__ingredient__name")
        )

        packaging_rows = list(
            packaging_base_qs.values(
                "product_packaging",
                "product_packaging__product__variant_name",
                "product_packaging__label",
                "product_packaging__product__price_per_kg_idr",
                "product_packaging__net_mass_kg",
            )
            .annotate(
                total_produced=Coalesce(Sum("quantity_produced"), ZERO_QTY12),
                total_bonus=Coalesce(Sum("bonus_quantity"), ZERO_QTY12),
                total_output=Coalesce(Sum(PACKAGING_OUTPUT_SUM), ZERO_QTY12),
                estimated_value_idr=Coalesce(
                    Sum(_estimated_packaging_line_value()),
                    _decimal_zero(24, 3),
                ),
            )
            .order_by("product_packaging__product__variant_name", "product_packaging__label")
        )

        ingredient_summary = ingredient_base_qs.aggregate(
            total_ingredients_used=Coalesce(Sum("quantity_used"), ZERO_QTY12),
        )
        packaging_summary = packaging_base_qs.aggregate(
            total_packages_produced=Coalesce(Sum("quantity_produced"), ZERO_QTY12),
            total_bonus_packages=Coalesce(Sum("bonus_quantity"), ZERO_QTY12),
            total_packages_output=Coalesce(Sum(PACKAGING_OUTPUT_SUM), ZERO_QTY12),
            estimated_production_value_idr=Coalesce(
                Sum(_estimated_packaging_line_value()),
                _decimal_zero(24, 3),
            ),
        )
        total_batches = ProductionBatch.objects.filter(
            production_date__gte=start_date,
            production_date__lte=end_date,
        ).count()

        payload = {
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "summary": {
                "total_batches": total_batches,
                **ingredient_summary,
                **packaging_summary,
            },
            "ingredient_usage": [
                {
                    "ingredient_inventory": row["ingredient_inventory"],
                    "ingredient_name": row["ingredient_inventory__ingredient__name"],
                    "unit": row["ingredient_inventory__ingredient__default_unit"],
                    "total_used": row["total_used"],
                }
                for row in ingredient_rows
            ],
            "packaging_output": [
                {
                    "product_packaging": row["product_packaging"],
                    "variant_name": row["product_packaging__product__variant_name"],
                    "packaging_label": row["product_packaging__label"],
                    "total_price_idr": _row_total_price_idr(row),
                    "total_produced": row["total_produced"],
                    "total_bonus": row["total_bonus"],
                    "total_output": row["total_output"],
                    "estimated_value_idr": row["estimated_value_idr"],
                }
                for row in packaging_rows
            ],
        }
        return Response(status=status.HTTP_200_OK, data=success_response(data=payload))


class MovementNoteEditMixin:
    """The ledger is immutable except for the note, which Admin/Owner may correct via PATCH."""

    http_method_names = ["get", "post", "patch", "head", "options"]

    def get_permissions(self):
        if self.action == "partial_update":
            return [IngredientInventoryAccess()]
        return super().get_permissions()

    def partial_update(self, request, *args, **kwargs):
        if set(request.data) != {"note"}:
            return Response(
                {"detail": "Hanya catatan mutasi yang dapat diubah.", "code": "validation_error"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        movement = self.get_object()
        note_field = self.get_serializer().fields["note"]
        try:
            movement.note = note_field.run_validation(request.data["note"])
        except DRFValidationError as exc:
            raise DRFValidationError({"note": exc.detail}) from exc
        movement.updated_by = request.user
        movement.save(update_fields=["note", "updated_by", "updated_at"])
        return Response(self.get_serializer(movement).data)


class IngredientStockMovementViewSet(
    MovementNoteEditMixin, InventorySummaryCacheMixin, AuditTrailMixin, viewsets.ModelViewSet
):
    serializer_class = IngredientStockMovementSerializer
    permission_classes = [IngredientStockMovementAccess]
    pagination_class = StandardResultsSetPagination
    filterset_class = IngredientStockMovementFilter
    filter_backends = [DjangoFilterBackend, PhraseSearchFilter, OrderingFilter]
    search_fields = ["ingredient_inventory__ingredient__name", "note"]
    ordering_fields = [
        "ingredient_inventory__ingredient__name",
        "movement_type",
        "quantity",
        "note",
        "movement_at",
        "id",
    ]
    ordering = ["-movement_at"]

    def get_queryset(self):
        return IngredientStockMovement.objects.select_related(
            "ingredient_inventory__ingredient",
            "purchase_in_order",
            "created_by",
            "updated_by",
        )

    @transaction.atomic
    def perform_create(self, serializer):
        movement = serializer.validated_data["movement_type"]
        qty = serializer.validated_data["quantity"]
        inventory = (
            IngredientInventory.objects.select_for_update()
            .select_related("ingredient")
            .get(pk=serializer.validated_data["ingredient_inventory"].pk)
        )

        if movement == StockMovementType.OUT and inventory.remaining_stock < qty:
            raise ValueError("Stok bahan tidak mencukupi untuk stock out.")

        if movement == StockMovementType.IN:
            unit_cost = Decimal(str(serializer.validated_data["unit_cost_idr"]))
            inventory.avg_cost_idr = weighted_moving_average(
                old_qty=inventory.remaining_stock,
                old_avg_unit_cost=inventory.avg_cost_idr,
                add_qty=qty,
                add_total_cost=Decimal(str(qty)) * unit_cost,
            )
            inventory.remaining_stock = inventory.remaining_stock + qty
            inventory.updated_by = self.request.user
            inventory.save(
                update_fields=["remaining_stock", "avg_cost_idr", "updated_by", "updated_at"]
            )
            serializer.save(
                ingredient_inventory=inventory,
                unit_cost_idr=unit_cost,
                created_by=self.request.user,
                updated_by=self.request.user,
            )
        else:
            unit_cost = inventory.avg_cost_idr
            inventory.remaining_stock = inventory.remaining_stock - qty
            inventory.updated_by = self.request.user
            inventory.save(update_fields=["remaining_stock", "updated_by", "updated_at"])
            serializer.save(
                ingredient_inventory=inventory,
                unit_cost_idr=unit_cost,
                created_by=self.request.user,
                updated_by=self.request.user,
            )
        self._touch_inventory_summary_cache()

    def create(self, request, *args, **kwargs):
        try:
            return super().create(request, *args, **kwargs)
        except ValueError as exc:
            return Response(
                {"detail": str(exc), "code": "validation_error"},
                status=status.HTTP_400_BAD_REQUEST,
            )

    @action(detail=False, methods=["post"], url_path="bulk")
    @transaction.atomic
    def bulk(self, request):
        """Create several goods movements in one request (one GR/GI document)."""
        payload = request.data
        items = payload if isinstance(payload, list) else payload.get("lines")
        if not isinstance(items, list) or len(items) == 0:
            return Response(
                {"detail": "Kirim minimal 1 baris mutasi.", "code": "validation_error"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        created = []
        try:
            for row in items:
                serializer = self.get_serializer(data=row)
                serializer.is_valid(raise_exception=True)
                self.perform_create(serializer)
                created.append(serializer.data)
        except ValueError as exc:
            return Response(
                {"detail": str(exc), "code": "validation_error"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(created, status=status.HTTP_201_CREATED)


class ProductStockMovementViewSet(
    MovementNoteEditMixin, InventorySummaryCacheMixin, AuditTrailMixin, viewsets.ModelViewSet
):
    serializer_class = ProductStockMovementSerializer
    permission_classes = [IngredientInventoryAccess]
    pagination_class = StandardResultsSetPagination
    filterset_class = ProductStockMovementFilter
    filter_backends = [DjangoFilterBackend, PhraseSearchFilter, OrderingFilter]
    search_fields = [
        "product__variant_name",
        "product_packaging__label",
        "product_packaging__product__variant_name",
        "note",
    ]
    ordering_fields = [
        "product__variant_name",
        "movement_type",
        "mass_grams",
        "bonus_mass_grams",
        "total_mass_grams",
        "note",
        "movement_at",
        "id",
    ]
    ordering = ["-movement_at"]

    def get_queryset(self):
        return ProductStockMovement.objects.select_related(
            "product",
            "sales_order",
            "product_packaging",
            "product_packaging__product",
            "created_by",
            "updated_by",
        ).annotate(
            total_mass_grams=ExpressionWrapper(
                F("mass_grams") + F("bonus_mass_grams"),
                output_field=DecimalField(max_digits=14, decimal_places=3),
            )
        )

    @transaction.atomic
    def perform_create(self, serializer):
        movement = serializer.validated_data["movement_type"]
        mass = serializer.validated_data["mass_grams"]
        bonus_mass = serializer.validated_data.get("bonus_mass_grams") or Decimal("0")
        prod = serializer.validated_data["product"]

        product = Product.objects.select_for_update().get(pk=prod.pk)

        if movement == StockMovementType.OUT and bonus_mass > 0:
            raise ValueError("Bonus massa hanya untuk stock in.")

        delta_mass = grams_delta_from_mass_fields(
            movement_type=movement,
            mass_grams=mass,
            bonus_mass_grams=bonus_mass,
        )

        next_mass = (product.remaining_mass_grams or Decimal("0")) + delta_mass
        if next_mass < 0:
            raise ValueError(
                "Stok produk (massa utama) tidak mencukupi untuk pengeluaran ini."
            )

        component = serializer.validated_data.get("stock_component") or ""
        if product.tracks_tepung:
            if movement == StockMovementType.IN and not component:
                component = StockComponent.GORENG
        else:
            component = ""
        tepung_mass = tepung_mass_for_movement(
            product,
            movement_type=movement,
            total_mass_grams=mass + bonus_mass,
            component=component,
        )
        tepung_before = product.tepung_mass_grams or Decimal("0")
        if movement == StockMovementType.IN:
            product.tepung_mass_grams = tepung_before + tepung_mass
        else:
            product.tepung_mass_grams = tepung_before - tepung_mass

        if movement == StockMovementType.IN:
            unit_cost_per_kg = Decimal(str(serializer.validated_data["unit_cost_per_kg_idr"]))
            add_mass = mass + bonus_mass
            add_total_cost = (add_mass / Decimal("1000")) * unit_cost_per_kg
            old_mass = product.remaining_mass_grams or Decimal("0")
            old_avg_per_g = Decimal(str(product.avg_cost_per_kg_idr or 0)) / Decimal("1000")
            new_avg_per_g = weighted_moving_average(
                old_qty=old_mass,
                old_avg_unit_cost=old_avg_per_g,
                add_qty=add_mass,
                add_total_cost=add_total_cost,
            )
            product.remaining_mass_grams = next_mass
            product.avg_cost_per_kg_idr = (new_avg_per_g * Decimal("1000")).quantize(
                Decimal("0.0001")
            )
            product.updated_by = self.request.user
            product.save(
                update_fields=[
                    "remaining_mass_grams",
                    "tepung_mass_grams",
                    "avg_cost_per_kg_idr",
                    "updated_by",
                    "updated_at",
                ]
            )
            serializer.save(
                unit_cost_per_kg_idr=unit_cost_per_kg,
                stock_component=component,
                tepung_mass_grams=tepung_mass,
                created_by=self.request.user,
                updated_by=self.request.user,
            )
        else:
            unit_cost_per_kg = product.avg_cost_per_kg_idr
            product.remaining_mass_grams = next_mass
            product.updated_by = self.request.user
            product.save(
                update_fields=["remaining_mass_grams", "tepung_mass_grams", "updated_by", "updated_at"]
            )
            serializer.save(
                unit_cost_per_kg_idr=unit_cost_per_kg,
                stock_component=component,
                tepung_mass_grams=tepung_mass,
                created_by=self.request.user,
                updated_by=self.request.user,
            )
        self._touch_inventory_summary_cache()

    def create(self, request, *args, **kwargs):
        try:
            return super().create(request, *args, **kwargs)
        except ValueError as exc:
            return Response(
                {"detail": str(exc), "code": "validation_error"},
                status=status.HTTP_400_BAD_REQUEST,
            )


class ProductionBatchViewSet(viewsets.ModelViewSet):
    serializer_class = ProductionBatchSerializer
    permission_classes = [InventoryAccess]
    pagination_class = StandardResultsSetPagination
    filterset_class = ProductionBatchFilter
    filter_backends = [DjangoFilterBackend, PhraseSearchFilter, OrderingFilter]
    search_fields = ["shift_label", "note"]
    ordering_fields = ["production_date", "shift_label", "note", "created_at", "updated_at"]
    ordering = ["-production_date", "-id"]
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        return ProductionBatch.objects.select_related("created_by", "updated_by").prefetch_related(
            "ingredient_usages__ingredient_inventory__ingredient",
            "packaging_outputs__product_packaging__product",
        )

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        try:
            serializer = self.get_serializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            data = serializer.validated_data

            ingredient_usages = data.pop("ingredient_usages_input")
            packaging_outputs = data.pop("packaging_outputs_input")

            batch = ProductionBatch.objects.create(
                **data,
                created_by=request.user,
                updated_by=request.user,
            )

            material_cost = Decimal("0")
            inv_ids = sorted({row["ingredient_inventory"].pk for row in ingredient_usages})
            inventories = {
                inv.pk: inv
                for inv in IngredientInventory.objects.select_for_update()
                .select_related("ingredient")
                .filter(pk__in=inv_ids)
                .order_by("pk")
            }
            for row in ingredient_usages:
                inventory = inventories[row["ingredient_inventory"].pk]
                quantity_used = row["quantity_used"]
                if inventory.remaining_stock < quantity_used:
                    raise ValueError(f"Stok bahan tidak cukup: {inventory.ingredient.name}")

                unit_cost = Decimal(str(inventory.avg_cost_idr or 0))
                material_cost += Decimal(str(quantity_used)) * unit_cost

                inventory.remaining_stock = inventory.remaining_stock - quantity_used
                inventory.updated_by = request.user
                inventory.save(update_fields=["remaining_stock", "updated_by", "updated_at"])

                ProductionIngredientUsage.objects.create(
                    batch=batch,
                    ingredient_inventory=inventory,
                    quantity_used=quantity_used,
                )
                IngredientStockMovement.objects.create(
                    ingredient_inventory=inventory,
                    movement_type=StockMovementType.OUT,
                    quantity=quantity_used,
                    unit_cost_idr=unit_cost,
                    note=f"PEMAKAIAN PRODUKSI BATCH #{batch.id}",
                    movement_at=batch.created_at,
                    created_by=request.user,
                    updated_by=request.user,
                )

            mass_in_by_pid: dict[int, Decimal] = {}
            for row in packaging_outputs:
                pkg = row["product_packaging"]
                quantity_produced = row["quantity_produced"]
                bonus_quantity = row.get("bonus_quantity") or Decimal("0")
                gm = Decimal(str(pkg.net_mass_kg)) * Decimal("1000") * (quantity_produced + bonus_quantity)
                pid = pkg.product_id
                mass_in_by_pid[pid] = mass_in_by_pid.get(pid, Decimal("0")) + gm

            total_output_g = sum(mass_in_by_pid.values(), Decimal("0"))
            batch.material_cost_idr = material_cost.quantize(Decimal("0.01"))
            batch.save(update_fields=["material_cost_idr"])

            # Allocate batch material cost to each product by output-mass share and
            # update the finished-goods moving-average cost per kg.
            batch_cost_per_kg_by_pid: dict[int, Decimal] = {}
            for pid in sorted(mass_in_by_pid.keys()):
                add_mass_g = mass_in_by_pid[pid]
                product_cost = (
                    material_cost * (add_mass_g / total_output_g)
                    if total_output_g > 0
                    else Decimal("0")
                )
                add_mass_kg = add_mass_g / Decimal("1000")
                batch_cost_per_kg_by_pid[pid] = (
                    product_cost / add_mass_kg if add_mass_kg > 0 else Decimal("0")
                )

                prod = Product.objects.select_for_update().get(pk=pid)
                old_mass_g = prod.remaining_mass_grams or Decimal("0")
                old_avg_per_g = Decimal(str(prod.avg_cost_per_kg_idr or 0)) / Decimal("1000")
                new_avg_per_g = weighted_moving_average(
                    old_qty=old_mass_g,
                    old_avg_unit_cost=old_avg_per_g,
                    add_qty=add_mass_g,
                    add_total_cost=product_cost,
                )
                prod.remaining_mass_grams = old_mass_g + add_mass_g
                prod.avg_cost_per_kg_idr = (new_avg_per_g * Decimal("1000")).quantize(Decimal("0.0001"))
                prod.updated_by = request.user
                prod.save(
                    update_fields=[
                        "remaining_mass_grams",
                        "avg_cost_per_kg_idr",
                        "updated_by",
                        "updated_at",
                    ]
                )

            for row in packaging_outputs:
                packaging = row["product_packaging"]
                quantity_produced = row["quantity_produced"]
                bonus_quantity = row.get("bonus_quantity") or Decimal("0")
                grams_per_pkg = Decimal(str(packaging.net_mass_kg)) * Decimal("1000")
                mass_main = grams_per_pkg * quantity_produced
                mass_bonus = grams_per_pkg * bonus_quantity

                ProductionPackagingOutput.objects.create(
                    batch=batch,
                    product_packaging=packaging,
                    quantity_produced=quantity_produced,
                    bonus_quantity=bonus_quantity,
                )
                ProductStockMovement.objects.create(
                    product=packaging.product,
                    product_packaging=packaging,
                    movement_type=StockMovementType.IN,
                    mass_grams=mass_main,
                    bonus_mass_grams=mass_bonus,
                    unit_cost_per_kg_idr=batch_cost_per_kg_by_pid.get(packaging.product_id),
                    stock_component=(
                        StockComponent.GORENG if packaging.product.tracks_tepung else ""
                    ),
                    note=f"HASIL PRODUKSI BATCH #{batch.id}",
                    movement_at=batch.created_at,
                    created_by=request.user,
                    updated_by=request.user,
                )

            output = self.get_serializer(batch)
            headers = self.get_success_headers(output.data)
            invalidate_inventory_summary_cache()
            return Response(output.data, status=status.HTTP_201_CREATED, headers=headers)
        except ValueError as exc:
            return Response(
                {"detail": str(exc), "code": "validation_error"},
                status=status.HTTP_400_BAD_REQUEST,
            )
