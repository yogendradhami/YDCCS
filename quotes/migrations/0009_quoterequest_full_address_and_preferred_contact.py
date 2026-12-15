from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("quotes", "0008_quoterequest_idempotency_key"),
    ]

    operations = [
        migrations.AddField(
            model_name="quoterequest",
            name="full_address",
            field=models.CharField(blank=True, max_length=255),
        ),
        migrations.AddField(
            model_name="quoterequest",
            name="preferred_contact",
            field=models.CharField(
                choices=[
                    ("call", "Call"),
                    ("message", "Message"),
                    ("email", "Email"),
                ],
                default="email",
                max_length=10,
            ),
        ),
        migrations.AlterField(
            model_name="quoterequest",
            name="suburb_postcode",
            field=models.CharField(blank=True, max_length=150),
        ),
    ]
