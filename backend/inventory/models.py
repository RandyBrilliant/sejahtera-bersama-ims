from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _


class TimeStampedModel(models.Model):
    """Abstract base model for created/updated timestamps."""

    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    updated_at = models.DateTimeField(_("updated at"), auto_now=True)

    class Meta:
        abstract = True


class AuditModel(TimeStampedModel):
    """Adds audit user tracking for create/update actions."""

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="%(app_label)s_%(class)s_created_records",
        verbose_name=_("created by"),
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="%(app_label)s_%(class)s_updated_records",
        verbose_name=_("updated by"),
    )

    class Meta:
        abstract = True


class Product(AuditModel):
    """
    Finished goods for bawang goreng inventory.

    Each row represents one bawang goreng type/variant (e.g., Original, Pedas),
    and each variant can have multiple packaging sizes via ProductPackaging.

    Bulk physical stock for the variant lives in remaining_mass_grams; kemasan store
    berat bersih in kg — grams per unit = net_mass_kg × 1000.
    """

    name = models.CharField(_("product name"), max_length=150, default="Bawang Goreng")
    variant_name = models.CharField(_("bawang goreng type"), max_length=100, db_index=True)
    price_per_kg_idr = models.PositiveBigIntegerField(
        _("price per kg (IDR)"),
        default=0,
        validators=[MinValueValidator(0)],
        help_text=_(
            "Fixed price per kilogram in Rupiah (set by admin). "
            "Each kemasan total is derived from this × net mass (kg)."
        ),
        db_index=True,
    )
    remaining_mass_grams = models.DecimalField(
        _("remaining mass (grams)"),
        max_digits=14,
        decimal_places=3,
        validators=[MinValueValidator(0)],
        default=0,
        help_text=_("Total bulk stock for this variant (shared across all kemasan)."),
    )
    tracks_tepung = models.BooleanField(
        _("track tepung separately"),
        default=False,
        help_text=_(
            "When enabled, stok utama is split into bawang goreng and tepung. "
            "Both lines are counted in remaining_mass_grams."
        ),
    )
    tepung_mass_grams = models.DecimalField(
        _("tepung mass (grams)"),
        max_digits=14,
        decimal_places=3,
        validators=[MinValueValidator(0)],
        default=0,
        help_text=_("Portion of remaining_mass_grams that is tepung (only when tracks_tepung)."),
    )
    avg_cost_per_kg_idr = models.DecimalField(
        _("average cost per kg (IDR)"),
        max_digits=14,
        decimal_places=4,
        validators=[MinValueValidator(0)],
        default=0,
        help_text=_(
            "Perpetual moving-average production cost per kg (material only). "
            "Updated when finished mass is added by a production batch; used as COGS basis on sale."
        ),
    )
    is_active = models.BooleanField(_("active"), default=True, db_index=True)

    class Meta:
        verbose_name = _("product")
        verbose_name_plural = _("products")
        ordering = ["variant_name"]
        constraints = [
            models.UniqueConstraint(
                fields=["name", "variant_name"],
                name="uq_product_name_variant",
            ),
        ]
        indexes = [
            models.Index(fields=["variant_name", "is_active"]),
            models.Index(fields=["created_by"]),
            models.Index(fields=["updated_by"]),
            models.Index(fields=["created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.name} - {self.variant_name}"


class PackagingType(models.TextChoices):
    """Outer packaging unit (jenis kemasan) chosen per sales order line."""

    KOTAK = "KTK", _("Kotak")
    BAL = "BAL", _("Bal")
    PCS = "PCS", _("Pcs")


class ProductPackaging(AuditModel):
    """
    Packaging variant for a product.

    Net weight (berat bersih) is stored in kilograms. Internal stock for the
    product variant remains in grams (remaining_mass_grams on Product).
    """

    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="packaging_variants",
        verbose_name=_("product"),
    )
    label = models.CharField(_("packaging label"), max_length=100)
    net_mass_kg = models.DecimalField(
        _("net mass (kg)"),
        max_digits=12,
        decimal_places=6,
        validators=[MinValueValidator(Decimal("0.000001"))],
    )
    sku = models.CharField(_("SKU"), max_length=50, blank=True)
    is_active = models.BooleanField(_("active"), default=True, db_index=True)

    class Meta:
        verbose_name = _("product packaging")
        verbose_name_plural = _("product packaging")
        ordering = ["product__name", "net_mass_kg", "label"]
        constraints = [
            # Same label may repeat with a different berat (e.g. "1 ONS" as 0.1 kg and as 20 kg).
            models.UniqueConstraint(
                fields=["product", "label", "net_mass_kg"],
                name="uq_product_packaging_label_mass_per_product",
            ),
        ]
        indexes = [
            models.Index(fields=["product", "is_active"]),
            models.Index(fields=["created_by"]),
            models.Index(fields=["updated_by"]),
            models.Index(fields=["net_mass_kg"]),
            models.Index(fields=["created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.product.name} - {self.label} ({self.net_mass_kg} kg)"


class StockUnit(models.TextChoices):
    """Units used to quantify ingredient stock."""

    KILOGRAM = "KG", _("Kilogram")
    LITER = "L", _("Liter")
    PIECE = "PCS", _("Piece")


class Ingredient(AuditModel):
    """Raw material master data (e.g., tepung, minyak, bawang, plastik)."""

    name = models.CharField(_("ingredient name"), max_length=100, unique=True)
    default_unit = models.CharField(
        _("default stock unit"),
        max_length=5,
        choices=StockUnit.choices,
        default=StockUnit.KILOGRAM,
        db_index=True,
    )
    is_active = models.BooleanField(_("active"), default=True, db_index=True)

    class Meta:
        verbose_name = _("ingredient")
        verbose_name_plural = _("ingredients")
        ordering = ["name"]
        indexes = [
            models.Index(fields=["default_unit", "is_active"]),
            models.Index(fields=["created_by"]),
            models.Index(fields=["updated_by"]),
            models.Index(fields=["created_at"]),
        ]

    def __str__(self) -> str:
        return self.name


class IngredientInventory(AuditModel):
    """Current stock snapshot for each ingredient."""

    ingredient = models.OneToOneField(
        Ingredient,
        on_delete=models.CASCADE,
        related_name="inventory",
        verbose_name=_("ingredient"),
    )
    remaining_stock = models.DecimalField(
        _("remaining stock"),
        max_digits=12,
        decimal_places=3,
        validators=[MinValueValidator(0)],
        default=0,
    )
    minimum_stock = models.DecimalField(
        _("minimum stock"),
        max_digits=12,
        decimal_places=3,
        validators=[MinValueValidator(0)],
        default=0,
    )
    avg_cost_idr = models.DecimalField(
        _("average cost (IDR)"),
        max_digits=14,
        decimal_places=2,
        validators=[MinValueValidator(0)],
        default=0,
        help_text=_(
            "Perpetual moving-average purchase cost per stock unit (kg/L/pcs). "
            "Updated on each verified purchase; used to value production consumption."
        ),
    )

    class Meta:
        verbose_name = _("ingredient inventory")
        verbose_name_plural = _("ingredient inventories")
        ordering = ["ingredient__name"]
        indexes = [
            models.Index(fields=["created_by"]),
            models.Index(fields=["updated_by"]),
            models.Index(fields=["remaining_stock"]),
            models.Index(fields=["minimum_stock"]),
            models.Index(fields=["created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.ingredient.name}: {self.remaining_stock} {self.ingredient.default_unit}"


class StockMovementType(models.TextChoices):
    IN = "IN", _("Stock In")
    OUT = "OUT", _("Stock Out")


class StockComponent(models.TextChoices):
    """Which line of stok utama a movement touches, for products with tracks_tepung."""

    GORENG = "GORENG", _("Bawang goreng")
    TEPUNG = "TEPUNG", _("Tepung")


class IngredientStockMovement(AuditModel):
    """Immutable ingredient stock movement ledger."""

    ingredient_inventory = models.ForeignKey(
        IngredientInventory,
        on_delete=models.PROTECT,
        related_name="stock_movements",
        verbose_name=_("ingredient inventory"),
    )
    purchase_in_order = models.ForeignKey(
        "purchase.PurchaseInOrder",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="stock_movements",
        verbose_name=_("purchase in order"),
        help_text=_("Order pembelian that produced this movement; null for manual entries."),
    )
    movement_type = models.CharField(
        _("movement type"),
        max_length=3,
        choices=StockMovementType.choices,
        db_index=True,
    )
    quantity = models.DecimalField(
        _("quantity"),
        max_digits=12,
        decimal_places=3,
        validators=[MinValueValidator(Decimal("0.001"))],
    )
    unit_cost_idr = models.DecimalField(
        _("unit cost (IDR)"),
        max_digits=14,
        decimal_places=2,
        validators=[MinValueValidator(0)],
        null=True,
        blank=True,
        help_text=_(
            "Cost per unit applied at this movement (audit): purchase price on IN, "
            "moving-average cost consumed on OUT. Null for legacy/manual rows."
        ),
    )
    note = models.TextField(_("note"), blank=True)
    movement_at = models.DateTimeField(_("movement at"), db_index=True)

    class Meta:
        verbose_name = _("ingredient stock movement")
        verbose_name_plural = _("ingredient stock movements")
        ordering = ["-movement_at", "-id"]
        indexes = [
            models.Index(fields=["ingredient_inventory", "movement_type"]),
            models.Index(fields=["created_by"]),
            models.Index(fields=["updated_by"]),
            models.Index(fields=["movement_at"]),
            models.Index(fields=["created_at"]),
        ]

    def save(self, *args, **kwargs):
        self.note = (self.note or "").strip().upper()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.ingredient_inventory.ingredient.name} {self.movement_type} {self.quantity}"


class ProductStockMovement(AuditModel):
    """Immutable finished-goods mass ledger (grams); optional kemasan row for context."""

    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="stock_movements",
        verbose_name=_("product"),
    )
    product_packaging = models.ForeignKey(
        ProductPackaging,
        on_delete=models.PROTECT,
        related_name="stock_movements",
        null=True,
        blank=True,
        verbose_name=_("product packaging"),
        help_text=_("Optional SKU context (production, sales lines); null for manual mass-only entries."),
    )
    sales_order = models.ForeignKey(
        "purchase.SalesOrder",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="stock_movements",
        verbose_name=_("sales order"),
        help_text=_("Order penjualan that produced this movement; null for manual entries."),
    )
    movement_type = models.CharField(
        _("movement type"),
        max_length=3,
        choices=StockMovementType.choices,
        db_index=True,
    )
    mass_grams = models.DecimalField(
        _("mass (grams)"),
        max_digits=14,
        decimal_places=3,
        validators=[MinValueValidator(Decimal("0.001"))],
        help_text=_("Main movement amount in grams (always positive)."),
    )
    bonus_mass_grams = models.DecimalField(
        _("bonus mass (grams)"),
        max_digits=14,
        decimal_places=3,
        validators=[MinValueValidator(0)],
        default=0,
        help_text=_("Additional grams on IN movements only."),
    )
    unit_cost_per_kg_idr = models.DecimalField(
        _("unit cost per kg (IDR)"),
        max_digits=14,
        decimal_places=4,
        validators=[MinValueValidator(0)],
        null=True,
        blank=True,
        help_text=_(
            "Production cost per kg at this movement (audit): batch cost on IN, "
            "moving-average cost on OUT (sale). Null for legacy/manual rows."
        ),
    )
    stock_component = models.CharField(
        _("stock component"),
        max_length=10,
        choices=StockComponent.choices,
        blank=True,
        default="",
        help_text=_(
            "For products with tracks_tepung: the line this movement targets. "
            "Blank on OUT means split proportionally between bawang goreng and tepung."
        ),
    )
    tepung_mass_grams = models.DecimalField(
        _("tepung mass (grams)"),
        max_digits=14,
        decimal_places=3,
        validators=[MinValueValidator(0)],
        default=0,
        help_text=_("Part of this movement's mass applied to the tepung line."),
    )
    note = models.TextField(_("note"), blank=True)
    movement_at = models.DateTimeField(_("movement at"), db_index=True)

    class Meta:
        verbose_name = _("product stock movement")
        verbose_name_plural = _("product stock movements")
        ordering = ["-movement_at", "-id"]
        indexes = [
            models.Index(fields=["product", "movement_type"]),
            models.Index(fields=["product_packaging", "movement_type"]),
            models.Index(fields=["created_by"]),
            models.Index(fields=["updated_by"]),
            models.Index(fields=["movement_at"]),
            models.Index(fields=["created_at"]),
        ]

    def save(self, *args, **kwargs):
        self.note = (self.note or "").strip().upper()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        pkg = ""
        if self.product_packaging_id:
            pkg = f" ({self.product_packaging.label})"
        return f"{self.product.variant_name}{pkg} {self.movement_type} {self.mass_grams} g"


class ProductionBatch(AuditModel):
    """Daily production record input by warehouse staff."""

    production_date = models.DateField(_("production date"), db_index=True)
    shift_label = models.CharField(_("shift label"), max_length=50, blank=True)
    note = models.TextField(_("note"), blank=True)
    material_cost_idr = models.DecimalField(
        _("material cost (IDR)"),
        max_digits=16,
        decimal_places=2,
        validators=[MinValueValidator(0)],
        default=0,
        help_text=_(
            "Total ingredient (material) cost consumed by this batch, valued at "
            "moving-average ingredient cost when the batch was recorded."
        ),
    )

    class Meta:
        verbose_name = _("production batch")
        verbose_name_plural = _("production batches")
        ordering = ["-production_date", "-id"]
        indexes = [
            models.Index(fields=["production_date"]),
            models.Index(fields=["created_by"]),
            models.Index(fields=["updated_by"]),
            models.Index(fields=["created_at"]),
        ]

    def save(self, *args, **kwargs):
        self.note = (self.note or "").strip().upper()
        self.shift_label = (self.shift_label or "").strip().upper()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"Batch {self.production_date} #{self.id}"


class ProductionIngredientUsage(models.Model):
    """Ingredient quantities consumed in one production batch."""

    batch = models.ForeignKey(
        ProductionBatch,
        on_delete=models.CASCADE,
        related_name="ingredient_usages",
        verbose_name=_("batch"),
    )
    ingredient_inventory = models.ForeignKey(
        IngredientInventory,
        on_delete=models.PROTECT,
        related_name="production_usages",
        verbose_name=_("ingredient inventory"),
    )
    quantity_used = models.DecimalField(
        _("quantity used"),
        max_digits=12,
        decimal_places=3,
        validators=[MinValueValidator(Decimal("0.001"))],
    )

    class Meta:
        verbose_name = _("production ingredient usage")
        verbose_name_plural = _("production ingredient usages")
        constraints = [
            models.UniqueConstraint(
                fields=["batch", "ingredient_inventory"],
                name="uq_batch_ingredient_usage",
            ),
        ]
        indexes = [
            models.Index(fields=["batch", "ingredient_inventory"]),
        ]


class ProductionPackagingOutput(models.Model):
    """Product package quantities produced in one production batch."""

    batch = models.ForeignKey(
        ProductionBatch,
        on_delete=models.CASCADE,
        related_name="packaging_outputs",
        verbose_name=_("batch"),
    )
    product_packaging = models.ForeignKey(
        ProductPackaging,
        on_delete=models.PROTECT,
        related_name="production_outputs",
        verbose_name=_("product packaging"),
    )
    quantity_produced = models.DecimalField(
        _("quantity produced"),
        max_digits=12,
        decimal_places=3,
        validators=[MinValueValidator(Decimal("0.001"))],
    )
    bonus_quantity = models.DecimalField(
        _("bonus quantity"),
        max_digits=12,
        decimal_places=3,
        validators=[MinValueValidator(0)],
        default=0,
    )

    class Meta:
        verbose_name = _("production packaging output")
        verbose_name_plural = _("production packaging outputs")
        constraints = [
            models.UniqueConstraint(
                fields=["batch", "product_packaging"],
                name="uq_batch_product_packaging_output",
            ),
        ]
        indexes = [
            models.Index(fields=["batch", "product_packaging"]),
        ]
