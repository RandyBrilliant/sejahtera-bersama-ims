
from django.db import migrations, models


def mark_verified_orders_committed(apps, schema_editor):
    """Verified orders already had their stock deducted at verify time."""
    SalesOrder = apps.get_model("purchase", "SalesOrder")
    SalesOrder.objects.filter(status="VERIFIED", stock_committed_at__isnull=True).update(
        stock_committed_at=models.F("verified_at")
    )


class Migration(migrations.Migration):

    dependencies = [
        ('purchase', '0017_alter_salesorderline_packaging_type'),
    ]

    operations = [
        migrations.AddField(
            model_name='salesorder',
            name='stock_committed_at',
            field=models.DateTimeField(blank=True, null=True, verbose_name='stock committed at'),
        ),
        migrations.RunPython(mark_verified_orders_committed, migrations.RunPython.noop),
    ]
