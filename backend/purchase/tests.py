from datetime import date, datetime, time
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from account.models import UserRole
from expenses.models import EntryKind, OperationalCashEntry, OperationalCategory
from inventory.models import Product, ProductPackaging
from purchase.models import Customer, OrderStatus, SalesOrder, SalesOrderLine

User = get_user_model()

HPP_URL = "/api/purchase/reports/hpp/"


class HppProfitReportViewTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("owner", full_name="Owner", role=UserRole.LEADERSHIP)
        self.staff = User.objects.create_user("staff", full_name="Staff", role=UserRole.SALES_STAFF)
        self.client = APIClient()

        self.product = Product.objects.create(
            name="Bawang Goreng",
            variant_name="Original",
            price_per_kg_idr=100000,
            avg_cost_per_kg_idr=Decimal("60000"),
        )
        self.pkg = ProductPackaging.objects.create(
            product=self.product, label="250g", net_mass_kg=Decimal("0.25")
        )
        self.customer = Customer.objects.create(name="Toko A", address="Jl. Test")

        verified_at = timezone.make_aware(datetime.combine(date(2026, 7, 10), time(12, 0)))
        order = SalesOrder.objects.create(
            order_code="SO-1",
            customer=self.customer,
            status=OrderStatus.VERIFIED,
            subtotal_idr=200000,
            total_idr=200000,
            verified_at=verified_at,
        )
        # 8 x 25000 = 200000 revenue; 8 x 0.25 = 2 kg; material COGS snapshot 120000.
        SalesOrderLine.objects.create(
            order=order,
            product_packaging=self.pkg,
            quantity=Decimal("8"),
            unit_price_idr=25000,
            cogs_material_idr=120000,
        )

        cat = OperationalCategory.objects.create(name="Listrik", entry_kind=EntryKind.EXPENSE)
        OperationalCashEntry.objects.create(
            direction=EntryKind.EXPENSE,
            category=cat,
            amount_idr=50000,
            occurred_on=date(2026, 7, 10),
            description="listrik",
        )

    def _get(self):
        return self.client.get(
            HPP_URL, {"start_date": "2026-07-01", "end_date": "2026-07-31"}
        )

    def test_owner_pl_totals(self):
        self.client.force_authenticate(self.owner)
        resp = self._get()
        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["revenue_idr"], 200000)
        self.assertEqual(data["cogs"]["material_idr"], 120000)
        self.assertEqual(data["cogs"]["total_idr"], 120000)
        self.assertEqual(data["gross_profit_idr"], 80000)
        self.assertEqual(data["opex"]["expenses_idr"], 50000)
        self.assertEqual(data["opex"]["total_idr"], 50000)
        self.assertEqual(data["net_profit_idr"], 30000)
        self.assertEqual(data["hpp_per_kg_idr"], 60000)
        self.assertEqual(len(data["by_variant"]), 1)
        self.assertEqual(data["by_variant"][0]["cogs_material_idr"], 120000)

    def test_non_owner_forbidden(self):
        self.client.force_authenticate(self.staff)
        self.assertEqual(self._get().status_code, 403)

    def test_requires_date_params(self):
        self.client.force_authenticate(self.owner)
        resp = self.client.get(HPP_URL)
        self.assertEqual(resp.status_code, 400)

    def test_excludes_orders_outside_range(self):
        self.client.force_authenticate(self.owner)
        resp = self.client.get(
            HPP_URL, {"start_date": "2026-08-01", "end_date": "2026-08-31"}
        )
        data = resp.json()["data"]
        self.assertEqual(data["revenue_idr"], 0)
        self.assertEqual(data["cogs"]["material_idr"], 0)


class SalesRevenueReportViewTests(TestCase):
    def test_sales_include_unpaid_orders_by_invoice_date(self):
        owner = User.objects.create_user("owner-rev", full_name="Owner", role=UserRole.LEADERSHIP)
        customer = Customer.objects.create(name="Toko R", address="Jl. R")
        product = Product.objects.create(
            name="Bawang Goreng", variant_name="Original", price_per_kg_idr=100000
        )
        small = ProductPackaging.objects.create(product=product, label="250g", net_mass_kg=Decimal("0.25"))
        large = ProductPackaging.objects.create(product=product, label="1 KG", net_mass_kg=Decimal("1"))

        def at_noon(day):
            return timezone.make_aware(datetime.combine(day, time(12, 0)))

        def order(code, status, invoice_date, lines, verified_on=None):
            total = sum(qty * price for _, qty, price in lines)
            obj = SalesOrder.objects.create(
                order_code=code,
                customer=customer,
                status=status,
                invoice_date=invoice_date,
                subtotal_idr=total,
                total_idr=total,
                verified_at=at_noon(verified_on) if verified_on else None,
            )
            for pkg, qty, price in lines:
                SalesOrderLine.objects.create(
                    order=obj, product_packaging=pkg, quantity=Decimal(qty), unit_price_idr=price
                )
            return obj

        big = [(large, 9, 100000)]
        # Invoiced in July, payment verified in August: a July sale, August revenue.
        order(
            "SO-R1",
            OrderStatus.VERIFIED,
            date(2026, 7, 1),
            [(small, 8, 25000), (large, 3, 100000)],
            verified_on=date(2026, 8, 2),
        )
        order("SO-R2", OrderStatus.AWAITING_PAYMENT, date(2026, 7, 31), [(small, 2, 25000)])
        order("SO-R3", OrderStatus.PAYMENT_PROOF_UPLOADED, date(2026, 7, 15), [(small, 4, 25000)])
        order("SO-R4", OrderStatus.CANCELLED, date(2026, 7, 5), big)
        order("SO-R5", OrderStatus.AWAITING_PAYMENT, date(2026, 8, 1), big)
        # No invoice date: falls back to the creation date.
        undated = order("SO-R6", OrderStatus.AWAITING_PAYMENT, None, [(large, 1, 100000)])
        SalesOrder.objects.filter(pk=undated.pk).update(created_at=at_noon(date(2026, 7, 20)))

        client = APIClient()
        client.force_authenticate(owner)
        resp = client.get(
            "/api/purchase/reports/sales-revenue/",
            {"start_date": "2026-07-01", "end_date": "2026-07-31"},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["summary"]["verified_order_count"], 0)
        summary = data["sales"]["summary"]
        self.assertEqual(Decimal(str(summary.pop("total_kg"))), Decimal("7.5"))
        self.assertEqual(
            summary,
            {
                "order_count": 4,
                "customer_count": 1,
                "total_idr": 750000,
                "subtotal_idr": 750000,
                "tax_idr": 0,
                "paid_idr": 500000,
                "paid_order_count": 1,
                "unpaid_idr": 250000,
                "unpaid_order_count": 3,
            },
        )
        items = [
            (r["product_packaging_id"],)
            + tuple(Decimal(str(r[k])) for k in ("total_quantity", "total_kg", "revenue_idr"))
            for r in data["sales"]["items"]
        ]
        self.assertEqual(
            items,
            [
                (large.pk, Decimal("4"), Decimal("4"), Decimal("400000")),
                (small.pk, Decimal("14"), Decimal("3.5"), Decimal("350000")),
            ],
        )


class CustomerTextUppercaseTests(TestCase):
    def test_address_and_notes_are_stored_uppercase(self):
        customer = Customer.objects.create(
            name="Toko A",
            address="jl. merdeka no. 1",
            notes="dekat pasar",
        )
        customer.refresh_from_db()
        self.assertEqual(customer.address, "JL. MERDEKA NO. 1")
        self.assertEqual(customer.notes, "DEKAT PASAR")
