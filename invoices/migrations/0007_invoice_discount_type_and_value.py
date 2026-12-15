from django.db import migrations, models
from django.db.models import F


def preserve_existing_discounts(apps, schema_editor):
    Invoice = apps.get_model("invoices", "Invoice")
    Invoice.objects.using(schema_editor.connection.alias).update(
        discount_value=F("discount_amount")
    )


class Migration(migrations.Migration):

    dependencies = [
        ("invoices", "0006_stripe_payment_tracking"),
    ]

    operations = [
        migrations.AddField(
            model_name="invoice",
            name="discount_type",
            field=models.CharField(
                choices=[
                    ("amount", "Fixed amount"),
                    ("percentage", "Percentage"),
                ],
                default="amount",
                max_length=12,
            ),
        ),
        migrations.AddField(
            model_name="invoice",
            name="discount_value",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                default=None,
                max_digits=10,
                null=True,
            ),
        ),
        migrations.RunPython(
            preserve_existing_discounts,
            migrations.RunPython.noop,
        ),
    ]
