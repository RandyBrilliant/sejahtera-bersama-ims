
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('inventory', '0018_packaging_label_mass_unique'),
        ('purchase', '0018_salesorder_stock_committed_at'),
    ]

    operations = [
        migrations.AddField(
            model_name='ingredientstockmovement',
            name='purchase_in_order',
            field=models.ForeignKey(blank=True, help_text='Order pembelian that produced this movement; null for manual entries.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='stock_movements', to='purchase.purchaseinorder', verbose_name='purchase in order'),
        ),
        migrations.AddField(
            model_name='productstockmovement',
            name='sales_order',
            field=models.ForeignKey(blank=True, help_text='Order penjualan that produced this movement; null for manual entries.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='stock_movements', to='purchase.salesorder', verbose_name='sales order'),
        ),
    ]
