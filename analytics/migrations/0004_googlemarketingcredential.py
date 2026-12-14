from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("analytics", "0003_activityevent_idempotency_key_and_more"),
    ]

    operations = [
        migrations.CreateModel(
            name="GoogleMarketingCredential",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "provider",
                    models.CharField(
                        choices=[
                            ("search_console", "Google Search Console"),
                            ("google_ads", "Google Ads"),
                        ],
                        max_length=30,
                        unique=True,
                    ),
                ),
                ("encrypted_credentials", models.TextField()),
                ("connected_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
        ),
    ]
