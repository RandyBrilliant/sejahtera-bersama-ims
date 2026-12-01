from django.db import migrations

SALES_PREFIX = "PENGIRIMAN PENJUALAN "
PURCHASE_PREFIX = "TERIMA PEMBELIAN "


def link_movements_to_orders(apps, schema_editor):
    """Link existing order-generated movements using the order code stored in the note."""
    ProductStockMovement = apps.get_model("inventory", "ProductStockMovement")
    IngredientStockMovement = apps.get_model("inventory", "IngredientStockMovement")
    SalesOrder = apps.get_model("purchase", "SalesOrder")
    PurchaseInOrder = apps.get_model("purchase", "PurchaseInOrder")

    sales_ids = {code.upper(): pk for pk, code in SalesOrder.objects.values_list("pk", "order_code")}
    for mv in ProductStockMovement.objects.filter(
        sales_order__isnull=True, note__startswith=SALES_PREFIX
    ).only("pk", "note"):
        pk = sales_ids.get(mv.note[len(SALES_PREFIX):].strip())
        if pk:
            ProductStockMovement.objects.filter(pk=mv.pk).update(sales_order_id=pk)

    purchase_ids = {
        code.upper(): pk for pk, code in PurchaseInOrder.objects.values_list("pk", "order_code")
    }
    for mv in IngredientStockMovement.objects.filter(
        purchase_in_order__isnull=True, note__startswith=PURCHASE_PREFIX
    ).only("pk", "note"):
        pk = purchase_ids.get(mv.note[len(PURCHASE_PREFIX):].strip())
        if pk:
            IngredientStockMovement.objects.filter(pk=mv.pk).update(purchase_in_order_id=pk)


class Migration(migrations.Migration):
    dependencies = [
        ("inventory", "0019_stock_movement_order_links"),
    ]

    operations = [
        migrations.RunPython(link_movements_to_orders, migrations.RunPython.noop),
    ]
