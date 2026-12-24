"""Integration tests for purchase/sales cancel locking and verify flows."""

from datetime import date, datetime, timedelta
from datetime import timezone as dt_timezone
from decimal import Decimal
from importlib import import_module
from io import BytesIO, StringIO

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from account.models import UserRole
from inventory.models import (
    Ingredient,
    Product,
    ProductPackaging,
    StockUnit,
)
from purchase.models import (
    Customer,
    OrderStatus,
    PurchaseInLine,
    PurchaseInOrder,
    SalesOrder,
    SalesOrderLine,
    _invoice_date_h_plus_one,
)

User = get_user_model()


class PurchaseCancelVerifyLockTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            "owner", full_name="Owner", role=UserRole.LEADERSHIP, password="pass"
        )
        self.warehouse = User.objects.create_user(
            "wh", full_name="WH", role=UserRole.WAREHOUSE_STAFF, password="pass"
        )
        self.client = APIClient()

        ingredient = Ingredient.objects.create(name="Bawang", default_unit=StockUnit.KILOGRAM)
        self.inv = ingredient.inventory
        self.inv.remaining_stock = Decimal("10")
        self.inv.minimum_stock = Decimal("1")
        self.inv.avg_cost_idr = Decimal("10000")
        self.inv.save()
        self.order = PurchaseInOrder.objects.create(
            order_code="PO-TEST-1",
            status=OrderStatus.PAYMENT_PROOF_UPLOADED,
            subtotal_idr=50000,
            total_idr=50000,
            payment_proof=SimpleUploadedFile("proof.jpg", b"fake", content_type="image/jpeg"),
        )
        PurchaseInLine.objects.create(
            order=self.order,
            ingredient_inventory=self.inv,
            quantity=Decimal("5"),
            unit_cost_idr=12000,
        )

    def test_owner_verify_increases_stock_and_avg_cost(self):
        self.client.force_authenticate(self.owner)
        resp = self.client.post(f"/api/purchase/purchase-in-orders/{self.order.pk}/verify/")
        self.assertEqual(resp.status_code, 200)
        self.inv.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, OrderStatus.VERIFIED)
        self.assertEqual(self.inv.remaining_stock, Decimal("15"))
        # (10*10000 + 5*12000) / 15 = 10666.666… → stored with 2 dp
        self.assertEqual(self.inv.avg_cost_idr, Decimal("10666.67"))
        movement = self.inv.stock_movements.get()
        self.assertEqual(movement.purchase_in_order_id, self.order.pk)

    def test_warehouse_cannot_verify(self):
        self.client.force_authenticate(self.warehouse)
        resp = self.client.post(f"/api/purchase/purchase-in-orders/{self.order.pk}/verify/")
        self.assertEqual(resp.status_code, 403)

    def test_cancel_blocked_when_verified(self):
        self.client.force_authenticate(self.owner)
        self.client.post(f"/api/purchase/purchase-in-orders/{self.order.pk}/verify/")
        resp = self.client.post(f"/api/purchase/purchase-in-orders/{self.order.pk}/cancel/")
        self.assertEqual(resp.status_code, 400)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, OrderStatus.VERIFIED)

    def test_cancel_then_verify_rejected(self):
        self.client.force_authenticate(self.warehouse)
        cancel = self.client.post(f"/api/purchase/purchase-in-orders/{self.order.pk}/cancel/")
        self.assertEqual(cancel.status_code, 200)
        self.client.force_authenticate(self.owner)
        verify = self.client.post(f"/api/purchase/purchase-in-orders/{self.order.pk}/verify/")
        self.assertEqual(verify.status_code, 400)
        self.inv.refresh_from_db()
        self.assertEqual(self.inv.remaining_stock, Decimal("10"))


class SalesCancelVerifyTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            "owner2", full_name="Owner", role=UserRole.LEADERSHIP, password="pass"
        )
        self.admin = User.objects.create_user(
            "admin2", full_name="Admin", role=UserRole.ADMIN, password="pass"
        )
        self.sales = User.objects.create_user(
            "sales2", full_name="Sales", role=UserRole.SALES_STAFF, password="pass"
        )
        self.warehouse = User.objects.create_user(
            "wh2", full_name="WH", role=UserRole.WAREHOUSE_STAFF, password="pass"
        )
        self.client = APIClient()

        self.product = Product.objects.create(
            name="Bawang Goreng",
            variant_name="Original",
            price_per_kg_idr=100000,
            remaining_mass_grams=Decimal("5000"),
            avg_cost_per_kg_idr=Decimal("60000"),
        )
        self.pkg = ProductPackaging.objects.create(
            product=self.product,
            label="250g",
            net_mass_kg=Decimal("0.25"),
        )
        self.customer = Customer.objects.create(name="Toko B", address="Jl. B")
        self.order = SalesOrder.objects.create(
            order_code="SO-TEST-1",
            customer=self.customer,
            status=OrderStatus.PAYMENT_PROOF_UPLOADED,
            subtotal_idr=50000,
            total_idr=50000,
            payment_proof=SimpleUploadedFile("proof.jpg", b"fake", content_type="image/jpeg"),
        )
        SalesOrderLine.objects.create(
            order=self.order,
            product_packaging=self.pkg,
            packaging_type="KTK",
            quantity=Decimal("4"),
            unit_price_idr=12500,
        )

    def test_verify_deducts_mass_and_sets_cogs(self):
        self.client.force_authenticate(self.owner)
        resp = self.client.post(f"/api/purchase/sales-orders/{self.order.pk}/verify/")
        self.assertEqual(resp.status_code, 200)
        self.product.refresh_from_db()
        self.order.refresh_from_db()
        # 4 * 0.25 kg * 1000 = 1000 g
        self.assertEqual(self.product.remaining_mass_grams, Decimal("4000"))
        line = self.order.lines.get()
        self.assertEqual(line.cogs_material_idr, 60000)

    def test_verify_takes_tepung_share_from_split_product(self):
        self.product.tracks_tepung = True
        self.product.tepung_mass_grams = Decimal("1000")
        self.product.save(update_fields=["tracks_tepung", "tepung_mass_grams"])
        self.client.force_authenticate(self.owner)
        resp = self.client.post(f"/api/purchase/sales-orders/{self.order.pk}/verify/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.product.refresh_from_db()
        # 1000 g sold from 5000 g stock that is 20% tepung -> 200 g tepung out.
        self.assertEqual(self.product.remaining_mass_grams, Decimal("4000"))
        self.assertEqual(self.product.tepung_mass_grams, Decimal("800"))
        movement = self.product.stock_movements.get()
        self.assertEqual(movement.tepung_mass_grams, Decimal("200"))

    def test_sales_staff_cannot_cancel(self):
        self.client.force_authenticate(self.sales)
        resp = self.client.post(f"/api/purchase/sales-orders/{self.order.pk}/cancel/")
        self.assertEqual(resp.status_code, 403)

    def test_sales_staff_can_edit_invoice_number_only(self):
        self.client.force_authenticate(self.sales)
        url = f"/api/purchase/sales-orders/{self.order.pk}/"
        ok = self.client.patch(url, {"invoice_number": "FAKTUR-123"}, format="json")
        self.assertEqual(ok.status_code, 200, ok.content)
        self.order.refresh_from_db()
        self.assertEqual(self.order.invoice_number, "FAKTUR-123")
        blocked = self.client.patch(url, {"notes": "X"}, format="json")
        self.assertEqual(blocked.status_code, 400)

    def test_admin_can_cancel_unverified(self):
        self.client.force_authenticate(self.admin)
        resp = self.client.post(f"/api/purchase/sales-orders/{self.order.pk}/cancel/")
        self.assertEqual(resp.status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, OrderStatus.CANCELLED)

    def test_warehouse_can_read_packing_fields_but_not_write(self):
        self.client.force_authenticate(self.warehouse)
        detail = self.client.get(f"/api/purchase/sales-orders/{self.order.pk}/")
        self.assertEqual(detail.status_code, 200)
        line = detail.data["lines"][0]
        self.assertEqual(line["product_name"], "Bawang Goreng")
        self.assertEqual(line["product_variant_name"], "Original")
        self.assertEqual(line["packaging_label"], "250g")
        self.assertEqual(line["packaging_type"], "KTK")
        self.assertEqual(Decimal(str(line["net_mass_kg"])), Decimal("0.25"))
        self.assertEqual(Decimal(str(line["quantity"])), Decimal("4"))

        listing = self.client.get("/api/purchase/sales-orders/")
        self.assertEqual(listing.status_code, 200)

        create = self.client.post(
            "/api/purchase/sales-orders/",
            {
                "customer": self.customer.pk,
                "lines": [{"product_packaging": self.pkg.pk, "quantity": "1"}],
            },
            format="json",
        )
        self.assertEqual(create.status_code, 403)


    def test_warehouse_can_tick_and_untick_prepared(self):
        self.client.force_authenticate(self.warehouse)
        url = f"/api/purchase/sales-orders/{self.order.pk}/set-prepared/"
        res = self.client.post(url, {"prepared": True}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertIsNotNone(res.data["prepared_at"])
        self.assertEqual(res.data["prepared_by"]["id"], self.warehouse.pk)

        res = self.client.post(url, {"prepared": False}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertIsNone(res.data["prepared_at"])
        self.assertIsNone(res.data["prepared_by"])

    def test_prepared_requires_boolean_and_open_order(self):
        self.client.force_authenticate(self.admin)
        url = f"/api/purchase/sales-orders/{self.order.pk}/set-prepared/"
        self.assertEqual(self.client.post(url, {}, format="json").status_code, 400)

        self.order.status = OrderStatus.CANCELLED
        self.order.save(update_fields=["status"])
        res = self.client.post(url, {"prepared": True}, format="json")
        self.assertEqual(res.status_code, 400)


    def test_envelope_pdf_renders(self):
        self.client.force_authenticate(self.warehouse)
        res = self.client.get(f"/api/purchase/sales-orders/{self.order.pk}/receipt-pdf/?mode=envelope")
        self.assertEqual(res.status_code, 200)
        self.assertIn("amplop", res["Content-Disposition"])
        self.assertTrue(b"".join(res.streaming_content).startswith(b"%PDF"))

    def test_envelope_text(self):
        from purchase.envelope_pdf import _product_name_text, _summary_text, _variant_texts

        line = self.order.lines.get()
        self.assertEqual(_summary_text(line), "4 KTK X 0.25 KG = 1 KG")
        self.assertEqual(_product_name_text([line]), "BAWANG GORENG")
        # Variant name only (no qty / kemasan), listed once even across lines.
        self.assertEqual(_variant_texts([line, line]), ["ORIGINAL"])

    def test_envelope_long_order_stays_clear_of_kepada(self):
        from unittest import mock

        from purchase import envelope_pdf
        from purchase.envelope_pdf import DEFAULT_ENVELOPE_LAYOUT as L

        line = self.order.lines.get()
        product = line.product_packaging.product
        for i in range(5):
            line.pk = None
            line.product_packaging = ProductPackaging.objects.create(
                product=product, label=f"KEMASAN {i}", net_mass_kg=Decimal(i + 2)
            )
            line.save()
        tops: list[tuple[float, str]] = []
        real = envelope_pdf._draw_left

        def spy(pdf, layout, x_mm, top_mm, text, font, size):
            tops.append((top_mm, text))
            return real(pdf, layout, x_mm, top_mm, text, font, size)

        with mock.patch.object(envelope_pdf, "_draw_left", side_effect=spy):
            envelope_pdf.build_sales_order_envelope_pdf(self.order)
        above = [top for top, text in tops if top < L.kepada_top]
        self.assertEqual(len(above), 6 + 1 + 1)  # summary rows + name + one shared variant
        self.assertLessEqual(max(above), L.kepada_top - L.kepada_clearance + 1e-6)

    def test_envelope_omits_phone_number(self):
        from unittest import mock

        from purchase import envelope_pdf

        self.order.customer.phone = "0812 3456 7890"
        self.order.customer.save()
        drawn: list[str] = []
        real = envelope_pdf._draw_left

        def spy(pdf, layout, x_mm, top_mm, text, font, size):
            drawn.append(text)
            return real(pdf, layout, x_mm, top_mm, text, font, size)

        with mock.patch.object(envelope_pdf, "_draw_left", side_effect=spy):
            envelope_pdf.build_sales_order_envelope_pdf(self.order)
        self.assertTrue(drawn)
        self.assertFalse(any("0812" in t for t in drawn), drawn)


class SalesStockReservedOnCreateTests(TestCase):
    """Stok utama is deducted when a sales order is created, not when it is verified."""

    def setUp(self):
        self.owner = User.objects.create_user(
            "owner4", full_name="Owner", role=UserRole.LEADERSHIP, password="pass"
        )
        self.admin = User.objects.create_user(
            "admin4", full_name="Admin", role=UserRole.ADMIN, password="pass"
        )
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.product = Product.objects.create(
            name="Bawang Goreng",
            variant_name="Original",
            price_per_kg_idr=100000,
            remaining_mass_grams=Decimal("5000"),
            avg_cost_per_kg_idr=Decimal("60000"),
        )
        self.pkg = ProductPackaging.objects.create(
            product=self.product, label="250g", net_mass_kg=Decimal("0.25")
        )
        self.pkg_half = ProductPackaging.objects.create(
            product=self.product, label="500g", net_mass_kg=Decimal("0.5")
        )
        self.customer = Customer.objects.create(name="Toko D", address="Jl. D")

    def _create(self, quantity="4", pkg=None):
        return self.client.post(
            "/api/purchase/sales-orders/",
            {
                "customer": self.customer.pk,
                "lines": [{"product_packaging": (pkg or self.pkg).pk, "quantity": quantity}],
            },
            format="json",
        )

    def _mass(self):
        self.product.refresh_from_db()
        return self.product.remaining_mass_grams

    def test_create_deducts_stock_and_links_movement(self):
        resp = self._create("4")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["status"], OrderStatus.AWAITING_PAYMENT)
        self.assertIsNotNone(resp.data["stock_committed_at"])
        self.assertEqual(self._mass(), Decimal("4000"))
        order = SalesOrder.objects.get(pk=resp.data["id"])
        movement = order.stock_movements.get()
        self.assertEqual(movement.movement_type, "OUT")
        self.assertEqual(movement.mass_grams, Decimal("1000"))
        self.assertEqual(order.lines.get().cogs_material_idr, 60000)

        listing = self.client.get(f"/api/inventory/product-stock-movements/?sales_order={order.pk}")
        self.assertEqual(listing.status_code, 200, listing.content)
        self.assertEqual(listing.data["results"][0]["sales_order_code"], order.order_code)

    def test_create_rejected_when_stock_short(self):
        resp = self._create("21")  # 5250 g > 5000 g
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("Stok utama tidak cukup", resp.data["detail"])
        self.assertEqual(SalesOrder.objects.count(), 0)
        self.assertEqual(self._mass(), Decimal("5000"))

    def test_verify_does_not_deduct_again(self):
        order_id = self._create("4").data["id"]
        order = SalesOrder.objects.get(pk=order_id)
        order.payment_proof = SimpleUploadedFile("proof.jpg", b"fake", content_type="image/jpeg")
        order.save(update_fields=["payment_proof"])
        self.client.force_authenticate(self.owner)
        resp = self.client.post(f"/api/purchase/sales-orders/{order_id}/verify/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._mass(), Decimal("4000"))
        self.assertEqual(order.stock_movements.count(), 1)

    def test_cancel_returns_stock(self):
        self.product.tracks_tepung = True
        self.product.tepung_mass_grams = Decimal("1000")
        self.product.save(update_fields=["tracks_tepung", "tepung_mass_grams"])
        order_id = self._create("4").data["id"]
        self.product.refresh_from_db()
        self.assertEqual(self.product.tepung_mass_grams, Decimal("800"))

        resp = self.client.post(f"/api/purchase/sales-orders/{order_id}/cancel/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.product.refresh_from_db()
        self.assertEqual(self.product.remaining_mass_grams, Decimal("5000"))
        self.assertEqual(self.product.tepung_mass_grams, Decimal("1000"))
        self.assertEqual(self.product.avg_cost_per_kg_idr, Decimal("60000"))
        back = self.product.stock_movements.get(movement_type="IN")
        self.assertEqual(back.sales_order_id, order_id)
        self.assertTrue(back.note.startswith("BATAL PENJUALAN"))

    def test_editing_lines_adjusts_only_changed_quantity(self):
        order_id = self._create("4").data["id"]
        url = f"/api/purchase/sales-orders/{order_id}/"

        # Same mass in a different kemasan (2 x 500 g = 4 x 250 g): no new movements.
        resp = self.client.patch(
            url, {"lines": [{"product_packaging": self.pkg_half.pk, "quantity": "2"}]}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        order = SalesOrder.objects.get(pk=order_id)
        self.assertEqual(order.stock_movements.count(), 1)
        self.assertEqual(order.lines.get().cogs_material_idr, 60000)
        self.assertEqual(self._mass(), Decimal("4000"))

        # Increase to 6 x 500 g = 3000 g.
        resp = self.client.patch(
            url, {"lines": [{"product_packaging": self.pkg_half.pk, "quantity": "6"}]}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._mass(), Decimal("2000"))

        # Too much: rejected, stock untouched.
        resp = self.client.patch(
            url, {"lines": [{"product_packaging": self.pkg_half.pk, "quantity": "11"}]}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(self._mass(), Decimal("2000"))
        self.assertEqual(SalesOrder.objects.get(pk=order_id).lines.get().quantity, Decimal("6"))

    def test_cancel_legacy_uncommitted_order_does_not_add_stock(self):
        order = SalesOrder.objects.create(
            order_code="SO-LEGACY-1", customer=self.customer, status=OrderStatus.AWAITING_PAYMENT
        )
        SalesOrderLine.objects.create(
            order=order, product_packaging=self.pkg, quantity=Decimal("4"), unit_price_idr=25000
        )
        resp = self.client.post(f"/api/purchase/sales-orders/{order.pk}/cancel/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._mass(), Decimal("5000"))
        self.assertFalse(order.stock_movements.exists())

    def _legacy_order(self, code="SO-LEGACY-2", status=OrderStatus.AWAITING_PAYMENT, quantity="4"):
        order = SalesOrder.objects.create(order_code=code, customer=self.customer, status=status)
        SalesOrderLine.objects.create(
            order=order, product_packaging=self.pkg, quantity=Decimal(quantity), unit_price_idr=25000
        )
        return order

    def test_backfill_command_deducts_open_legacy_orders_once(self):
        from django.core.management import call_command

        awaiting = self._legacy_order("SO-LEGACY-A")
        paid = self._legacy_order("SO-LEGACY-B", status=OrderStatus.PAYMENT_PROOF_UPLOADED)
        cancelled = self._legacy_order("SO-LEGACY-C", status=OrderStatus.CANCELLED)
        call_command("commit_open_sales_stock", stdout=StringIO())
        self.assertEqual(self._mass(), Decimal("3000"))  # 5000 - 2 x (4 x 250 g)
        for order in (awaiting, paid):
            order.refresh_from_db()
            self.assertIsNotNone(order.stock_committed_at)
        cancelled.refresh_from_db()
        self.assertIsNone(cancelled.stock_committed_at)

        # Re-running changes nothing; verifying afterwards does not deduct again.
        call_command("commit_open_sales_stock", stdout=StringIO())
        self.assertEqual(self._mass(), Decimal("3000"))

    def test_backfill_command_skips_order_when_stock_short(self):
        from django.core.management import call_command

        short = self._legacy_order("SO-LEGACY-BIG", quantity="40")  # 10 kg > 5 kg available
        out = StringIO()
        call_command("commit_open_sales_stock", stdout=out)
        self.assertIn("skipped SO-LEGACY-BIG", out.getvalue())
        self.assertEqual(self._mass(), Decimal("5000"))
        short.refresh_from_db()
        self.assertIsNone(short.stock_committed_at)

    def _movement_days(self, order_id):
        moves = self.product.stock_movements.filter(sales_order_id=order_id)
        return {timezone.localdate(mv.movement_at) for mv in moves}

    def test_order_for_later_date_holds_stock_now_and_is_dated_by_invoice(self):
        later = timezone.localdate() + timedelta(days=17)
        resp = self.client.post(
            "/api/purchase/sales-orders/",
            {
                "customer": self.customer.pk,
                "invoice_date": later.isoformat(),
                "lines": [{"product_packaging": self.pkg.pk, "quantity": "4"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order_id = resp.data["id"]
        self.assertEqual(self._mass(), Decimal("4000"))
        self.assertEqual(self._movement_days(order_id), {later})
        movement = self.product.stock_movements.get()
        self.assertEqual(timezone.localdate(movement.created_at), timezone.localdate())

        # Rescheduling and changing quantity keep every row on the new date.
        moved = later + timedelta(days=3)
        url = f"/api/purchase/sales-orders/{order_id}/"
        resp = self.client.patch(
            url,
            {
                "invoice_date": moved.isoformat(),
                "lines": [{"product_packaging": self.pkg.pk, "quantity": "6"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._mass(), Decimal("3500"))
        self.assertEqual(self.product.stock_movements.count(), 3)
        self.assertEqual(self._movement_days(order_id), {moved})

        # Cancelling nets the order to zero on that same date.
        self.client.post(f"{url}cancel/")
        self.assertEqual(self._mass(), Decimal("5000"))
        self.assertEqual(self._movement_days(order_id), {moved})

    def _create_dated(self, day, quantity):
        return self.client.post(
            "/api/purchase/sales-orders/",
            {
                "customer": self.customer.pk,
                "invoice_date": day.isoformat(),
                "lines": [{"product_packaging": self.pkg.pk, "quantity": quantity}],
            },
            format="json",
        )

    def test_short_stock_is_rejected_up_to_the_default_invoice_date(self):
        for day in (timezone.localdate(), _invoice_date_h_plus_one()):
            with self.subTest(day=day):
                self.assertEqual(self._create_dated(day, "40").status_code, 400)
        self.assertFalse(SalesOrder.objects.exists())

    def test_later_order_waits_for_stock_when_short(self):
        later = _invoice_date_h_plus_one() + timedelta(days=1)
        resp = self._create_dated(later, "40")  # 10 kg > 5 kg available
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertIsNone(resp.data["stock_committed_at"])
        self.assertEqual(resp.data["total_idr"], 1000000)
        order = SalesOrder.objects.get(pk=resp.data["id"])
        self.assertEqual(self._mass(), Decimal("5000"))
        self.assertFalse(order.stock_movements.exists())
        url = "/api/purchase/sales-orders/"
        pending = self.client.get(url, {"stock_pending": "true"})
        self.assertEqual([r["id"] for r in pending.data["results"]], [order.pk])

        # Still short after an edit: saved and still waiting.
        def edit(quantity):
            return self.client.patch(
                f"{url}{order.pk}/",
                {"lines": [{"product_packaging": self.pkg.pk, "quantity": quantity}]},
                format="json",
            )

        resp = edit("36")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIsNone(resp.data["stock_committed_at"])
        self.assertEqual(self._mass(), Decimal("5000"))

        # Stock arrives: deducted once, dated by the invoice date.
        Product.objects.filter(pk=self.product.pk).update(remaining_mass_grams=Decimal("20000"))
        self.assertEqual(self.client.post(f"{url}{order.pk}/commit-stock/").status_code, 200)
        self.assertEqual(self._mass(), Decimal("11000"))
        self.assertEqual(self._movement_days(order.pk), {later})

    def test_backfill_dates_movement_by_invoice_date(self):
        from django.core.management import call_command

        order = self._legacy_order()
        SalesOrder.objects.filter(pk=order.pk).update(invoice_date=date(2026, 10, 15))
        call_command("commit_open_sales_stock", stdout=StringIO())
        self.assertEqual(self._movement_days(order.pk), {date(2026, 10, 15)})

    def test_migration_redates_only_sales_movements(self):
        migration = import_module("inventory.migrations.0021_sales_movements_use_invoice_date")
        dated = self._create("1").data["id"]
        undated = self._create("1").data["id"]
        SalesOrder.objects.filter(pk=dated).update(invoice_date=date(2026, 10, 15))
        SalesOrder.objects.filter(pk=undated).update(
            invoice_date=None,
            created_at=datetime(2026, 11, 2, 18, 0, tzinfo=dt_timezone.utc),  # 3 Nov in Jakarta
        )
        moves = self.product.stock_movements
        written = datetime(2026, 12, 11, 18, 30, tzinfo=dt_timezone.utc)
        moves.update(movement_at=written, created_at=written)
        manual = moves.create(
            product=self.product, movement_type="IN", mass_grams=Decimal("1"), movement_at=written
        )
        migration.use_invoice_date(apps, None)
        self.assertEqual(self._movement_days(dated), {date(2026, 10, 15)})
        self.assertEqual(self._movement_days(undated), {date(2026, 11, 3)})
        manual.refresh_from_db()
        self.assertEqual(manual.movement_at, written)
        self.assertEqual(self._mass(), Decimal("4500"))

        migration.use_recorded_time(apps, None)
        self.assertEqual(moves.get(sales_order_id=dated).movement_at, written)

    def test_movements_can_be_filtered_by_day(self):
        order_id = self._create("1").data["id"]
        # 23:30 on 31 Oct in Jakarta.
        self.product.stock_movements.update(
            movement_at=datetime(2026, 10, 31, 16, 30, tzinfo=dt_timezone.utc)
        )
        url = "/api/inventory/product-stock-movements/"
        october = self.client.get(url, {"start_date": "2026-10-01", "end_date": "2026-10-31"})
        self.assertEqual([r["sales_order"] for r in october.data["results"]], [order_id])
        november = self.client.get(url, {"start_date": "2026-11-01"})
        self.assertEqual(november.data["count"], 0)

    def test_pending_stock_orders_are_listed_and_can_be_committed(self):
        list_url = "/api/purchase/sales-orders/"
        self._create("1")
        self._legacy_order("SO-LEGACY-X", status=OrderStatus.CANCELLED)
        order = self._legacy_order("SO-LEGACY-Y", quantity="40")  # 10 kg, 4.75 kg available
        listed = self.client.get(list_url, {"stock_pending": "true"})
        self.assertEqual([r["order_code"] for r in listed.data["results"]], ["SO-LEGACY-Y"])

        commit_url = f"{list_url}{order.pk}/commit-stock/"
        resp = self.client.post(commit_url)
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Stok utama tidak cukup", resp.data["detail"])
        self.assertEqual(self._mass(), Decimal("4750"))

        for role in (UserRole.SALES_STAFF, UserRole.WAREHOUSE_STAFF):
            staff = User.objects.create_user(f"st-{role}".lower(), full_name="Staf", role=role)
            self.client.force_authenticate(staff)
            self.assertEqual(self.client.post(commit_url).status_code, 403)
        self.client.force_authenticate(self.admin)

        Product.objects.filter(pk=self.product.pk).update(remaining_mass_grams=Decimal("12000"))
        self.assertEqual(self.client.post(commit_url).status_code, 200)
        self.assertEqual(self._mass(), Decimal("2000"))
        self.assertEqual(self.client.post(commit_url).status_code, 400)  # never twice
        self.assertEqual(self._mass(), Decimal("2000"))
        self.assertEqual(self.client.get(list_url, {"stock_pending": "true"}).data["count"], 0)

    def test_editing_legacy_order_lines_deducts_stock(self):
        order = self._legacy_order()
        resp = self.client.patch(
            f"/api/purchase/sales-orders/{order.pk}/",
            {"lines": [{"product_packaging": self.pkg.pk, "quantity": "6"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._mass(), Decimal("3500"))  # 6 x 250 g
        order.refresh_from_db()
        self.assertIsNotNone(order.stock_committed_at)

    def test_inventory_summary_cache_cleared(self):
        from django.core.cache import cache

        from inventory.summary import INVENTORY_SUMMARY_CACHE_KEY

        cache.set(INVENTORY_SUMMARY_CACHE_KEY, {"stale": True})
        with self.captureOnCommitCallbacks(execute=True):
            self._create("4")
        self.assertIsNone(cache.get(INVENTORY_SUMMARY_CACHE_KEY))


class SalesLinePackagingTypeTests(TestCase):
    """Jenis kemasan (Bal / Kotak / Pcs) is chosen per sales line, not on the kemasan master."""

    def setUp(self):
        self.owner = User.objects.create_user(
            "owner3", full_name="Owner", role=UserRole.LEADERSHIP, password="pass"
        )
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        self.product = Product.objects.create(
            name="Bawang Goreng",
            variant_name="Original",
            price_per_kg_idr=100000,
            remaining_mass_grams=Decimal("500000"),  # orders now take stock on creation
        )
        self.pkg = ProductPackaging.objects.create(
            product=self.product, label="1/2 KG", net_mass_kg=Decimal("0.5")
        )
        self.customer = Customer.objects.create(name="Toko C", address="Jl. C")

    def _create(self, lines):
        return self.client.post(
            "/api/purchase/sales-orders/",
            {"customer": self.customer.pk, "lines": lines},
            format="json",
        )

    def test_custom_per_kg_price_is_kept_exactly(self):
        # 16.667/kg on a 0,1 kg kemasan used to come back as 16.670/kg (package price rounded).
        ons = ProductPackaging.objects.create(product=self.product, label="1 ONS", net_mass_kg=Decimal("0.1"))
        resp = self._create(
            [{"product_packaging": ons.pk, "quantity": "2000", "unit_price_per_kg_idr": 16667}]
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        line = resp.data["lines"][0]
        self.assertEqual(line["unit_price_per_kg_idr"], 16667)
        # 2000 x 0,1 kg = 200 kg x 16.667 = 3.333.400 (not 2000 x 1.667 = 3.334.000).
        self.assertEqual(line["line_total_idr"], 3333400)
        order = SalesOrder.objects.get(pk=resp.data["id"])
        self.assertEqual(order.total_idr, 3333400)

    def test_catalog_price_is_stored_per_kg(self):
        resp = self._create([{"product_packaging": self.pkg.pk, "quantity": "3"}])
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["lines"][0]["unit_price_per_kg_idr"], 100000)

    def test_defaults_to_bal(self):
        resp = self._create([{"product_packaging": self.pkg.pk, "quantity": "2"}])
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["lines"][0]["packaging_type"], "BAL")

    def test_same_kemasan_with_every_type_is_allowed(self):
        resp = self._create(
            [
                {"product_packaging": self.pkg.pk, "packaging_type": "BAL", "quantity": "2"},
                {"product_packaging": self.pkg.pk, "packaging_type": "KTK", "quantity": "3"},
                {"product_packaging": self.pkg.pk, "packaging_type": "PCS", "quantity": "4"},
            ]
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        types = sorted(line["packaging_type"] for line in resp.data["lines"])
        self.assertEqual(types, ["BAL", "KTK", "PCS"])

    def test_same_kemasan_and_type_is_rejected(self):
        resp = self._create(
            [
                {"product_packaging": self.pkg.pk, "packaging_type": "KTK", "quantity": "2"},
                {"product_packaging": self.pkg.pk, "packaging_type": "KTK", "quantity": "3"},
            ]
        )
        self.assertEqual(resp.status_code, 400)

    def test_invalid_type_is_rejected(self):
        resp = self._create(
            [{"product_packaging": self.pkg.pk, "packaging_type": "XYZ", "quantity": "2"}]
        )
        self.assertEqual(resp.status_code, 400)

    def test_update_changes_line_type(self):
        created = self._create([{"product_packaging": self.pkg.pk, "quantity": "2"}])
        resp = self.client.patch(
            f"/api/purchase/sales-orders/{created.data['id']}/",
            {"lines": [{"product_packaging": self.pkg.pk, "packaging_type": "KTK", "quantity": "2"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["lines"][0]["packaging_type"], "KTK")

    def test_receipt_uses_line_type(self):
        from purchase.receipt_pdf import _line_qty_display

        order = SalesOrder.objects.create(order_code="SO-TEST-PT", customer=self.customer)
        line = SalesOrderLine.objects.create(
            order=order,
            product_packaging=self.pkg,
            packaging_type="KTK",
            quantity=Decimal("4"),
            unit_price_idr=50000,
        )
        self.assertEqual(_line_qty_display(line), "4 KTK X 0.5 KG")

        line.packaging_type = "PCS"
        self.assertEqual(_line_qty_display(line), "4 PCS X 0.5 KG")


class PreprintedReceiptLayoutTests(TestCase):
    """Nota lama overlay must keep each value inside its pre-printed field."""

    def setUp(self):
        product = Product.objects.create(name="Bawang Goreng", variant_name="NYONYA MERAH")
        pkg = ProductPackaging.objects.create(
            product=product, label="5 KG @ 2 ONS", net_mass_kg=Decimal("0.2")
        )
        customer = Customer.objects.create(
            name="ASRI", address="JL. MASJID KOMPLEK PASAR INDUK, LAMBARO, B ACEH"
        )
        self.order = SalesOrder.objects.create(
            order_code="SO-TEST-RCPT",
            customer=customer,
            invoice_date=date(2026, 10, 13),
            total_idr=8600000,
        )
        SalesOrderLine.objects.create(
            order=self.order, product_packaging=pkg, quantity=Decimal("1000"), unit_price_idr=8600
        )

    def _draw(self):
        """Render the overlay and return {text: (left_mm, right_mm, font_size)}."""
        from reportlab.lib.units import mm
        from reportlab.pdfgen import canvas

        from purchase.receipt_pdf import DEFAULT_LAYOUT, PAGE_SIZE, _draw_values

        drawn = {}

        class Recorder(canvas.Canvas):
            def drawString(self, x, y, text, *args, **kwargs):
                width = self.stringWidth(text, self._fontname, self._fontsize)
                drawn[text] = (x / mm, (x + width) / mm, self._fontsize)
                return super().drawString(x, y, text, *args, **kwargs)

            def drawRightString(self, x, y, text, *args, **kwargs):
                width = self.stringWidth(text, self._fontname, self._fontsize)
                drawn[text] = ((x - width) / mm, x / mm, self._fontsize)
                return super().drawRightString(x, y, text, *args, **kwargs)

            def drawText(self, text_obj):
                # Every string ends up here (incl. _draw_fitted cells); keep raw operators.
                self.codes.append(text_obj.getCode())
                return super().drawText(text_obj)

        pdf = Recorder(BytesIO(), pagesize=PAGE_SIZE)
        pdf.codes = self.codes = []
        _draw_values(
            pdf, DEFAULT_LAYOUT, self.order, list(self.order.lines.all()), include_faktur_number=False
        )
        return drawn

    def test_day_and_date_are_split_around_tgl_label(self):
        drawn = self._draw()
        # Pad prints "tgl." at ~102.6–106.7 mm between the two blanks.
        self.assertLess(drawn["SELASA"][1], 102.6)
        self.assertGreater(drawn["13-10-2026"][0], 106.7)

    def test_address_uses_pad_lines_at_readable_size(self):
        drawn = self._draw()
        address_lines = [k for k in drawn if k.startswith("JL.") or "ACEH" in k]
        self.assertTrue(address_lines)
        for text in address_lines:
            self.assertGreaterEqual(drawn[text][2], 8.0, text)

    def test_all_address_lines_share_the_first_line_left_edge(self):
        from purchase.receipt_pdf import DEFAULT_LAYOUT

        drawn = self._draw()
        first = [k for k in drawn if k.startswith("JL.")]
        self.assertEqual(len(first), 1)
        self.assertAlmostEqual(drawn[first[0]][0], DEFAULT_LAYOUT.preprinted_address_first_left, places=3)
        rest = [k for k in drawn if "ACEH" in k and not k.startswith("JL.")]
        self.assertTrue(rest, "expected the alamat to wrap onto a second line")
        for text in rest:
            self.assertAlmostEqual(drawn[text][0], DEFAULT_LAYOUT.preprinted_address_first_left, places=3)

    def test_buyer_name_is_not_smaller_than_address(self):
        from purchase.receipt_pdf import DEFAULT_LAYOUT

        self.order.customer.name = "PT SUKSES USAHA NIRWANA"
        self.order.customer.save()
        self._draw()
        name_codes = [code for code in self.codes if "PT SUKSES USAHA NIRWANA" in code]
        self.assertEqual(len(name_codes), 1, self.codes)
        # Condensed horizontally, but never printed below the alamat font size.
        size = float(name_codes[0].split(" Tf")[0].split()[-1])
        self.assertGreaterEqual(size, DEFAULT_LAYOUT.font_buyer_address)

    def test_rows_sit_above_pad_rules(self):
        from purchase.receipt_pdf import DEFAULT_LAYOUT

        # Pad rules at 43.7 + n * 6.3 mm; baselines must land inside a cell, near its bottom rule.
        for index in range(DEFAULT_LAYOUT.row_count):
            baseline = DEFAULT_LAYOUT.first_row_baseline_top + index * DEFAULT_LAYOUT.row_height
            offset = (baseline - 43.7) % 6.3
            self.assertGreater(offset, 4.0, baseline)

    def test_single_letter_stays_with_next_word(self):
        from reportlab.pdfgen import canvas

        from purchase.receipt_pdf import FONT, PAGE_SIZE, _wrap_into_slots

        pdf = canvas.Canvas(BytesIO(), pagesize=PAGE_SIZE)
        lines, _ = _wrap_into_slots(pdf, "JL PA JALIL, KP BARU, B ACEH", FONT, 11, 8, [55, 55])
        self.assertFalse(any(line.endswith(" B") for line in lines), lines)
        self.assertTrue(any("B ACEH" in line for line in lines), lines)

    def test_total_kg_is_printed_under_items(self):
        self._draw()
        # 1000 kemasan x 0.2 kg.
        self.assertTrue(any("TOTAL: 200 KG" in code for code in self.codes), self.codes)

    def test_banyaknya_is_printed_condensed(self):
        self._draw()
        self.assertTrue(any("NYONYA MERAH" in code for code in self.codes))
        qty_codes = [code for code in self.codes if "(1000 BAL X 0.2 KG)" in code]
        self.assertEqual(len(qty_codes), 1, self.codes)
        # Condensed horizontally so it keeps the full 12pt height.
        self.assertIn("/F1 12 Tf", qty_codes[0])
        self.assertIn("44 Tz", qty_codes[0])


class OrderCodeFollowsTransactionDateTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            "admin_date", full_name="Admin", role=UserRole.ADMIN, password="pass"
        )
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.product = Product.objects.create(
            name="Bawang Goreng",
            variant_name="Original",
            price_per_kg_idr=100000,
            remaining_mass_grams=Decimal("100000"),
            avg_cost_per_kg_idr=Decimal("60000"),
        )
        self.pkg = ProductPackaging.objects.create(
            product=self.product, label="250g", net_mass_kg=Decimal("0.25")
        )
        self.customer = Customer.objects.create(name="Toko C", address="Jl. C")

    def _create(self, invoice_date):
        resp = self.client.post(
            "/api/purchase/sales-orders/",
            {
                "customer": self.customer.pk,
                "invoice_date": invoice_date,
                "lines": [{"product_packaging": self.pkg.pk, "quantity": "1"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_code_uses_invoice_date_and_continues_sequence(self):
        first = self._create("2026-12-13")
        self.assertEqual(first["order_code"], "SO-20261213-0001")
        self.assertEqual(first["invoice_number"], "SO-20261213-0001")
        other_day = self._create("2026-12-05")
        self.assertEqual(other_day["order_code"], "SO-20261205-0001")
        second = self._create("2026-12-13")
        self.assertEqual(second["order_code"], "SO-20261213-0002")

    def test_list_sorted_by_transaction_date(self):
        later = self._create("2026-12-13")
        earlier = self._create("2026-12-05")
        resp = self.client.get("/api/purchase/sales-orders/")
        codes = [row["order_code"] for row in resp.data["results"]]
        self.assertEqual(codes, [later["order_code"], earlier["order_code"]])
        asc = self.client.get("/api/purchase/sales-orders/?ordering=invoice_date")
        self.assertEqual(
            [row["order_code"] for row in asc.data["results"]],
            [earlier["order_code"], later["order_code"]],
        )


class CustomerSearchRankingTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            "admin_cust", full_name="Admin", role=UserRole.ADMIN, password="pass"
        )
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        for name, address in [
            ("ABADI JAYA", "JL. MAWAR"),
            ("TOKO BUDI", "JL. MELATI"),
            ("BERKAH", "JL. ANGGREK"),
            ("CAHAYA", "JL. BANDUNG"),
        ]:
            Customer.objects.create(name=name, address=address)

    def test_names_starting_with_term_come_first(self):
        resp = self.client.get("/api/purchase/customers/?search=b&ordering=name")
        names = [row["name"] for row in resp.data["results"]]
        self.assertEqual(names, ["BERKAH", "ABADI JAYA", "TOKO BUDI", "CAHAYA"])
