from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("bookings", "0014_booking_assigned_employees"),
    ]

    operations = [
        migrations.AlterField(
            model_name="booking",
            name="suburb_postcode",
            field=models.CharField(blank=True, max_length=150),
        ),
    ]
