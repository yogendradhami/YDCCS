from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("analytics", "0004_googlemarketingcredential"),
    ]

    operations = [
        migrations.CreateModel(
            name="WebsiteIntelligenceReport",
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
                    "period_type",
                    models.CharField(
                        choices=[
                            ("weekly", "Weekly"),
                            ("monthly", "Monthly"),
                        ],
                        max_length=10,
                    ),
                ),
                ("period_start", models.DateField()),
                ("period_end", models.DateField()),
                ("summary", models.JSONField(default=dict)),
                ("generated_at", models.DateTimeField(auto_now=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "ordering": ["-period_end", "-generated_at"],
            },
        ),
        migrations.AddConstraint(
            model_name="websiteintelligencereport",
            constraint=models.UniqueConstraint(
                fields=("period_type", "period_start", "period_end"),
                name="analytics_unique_website_intelligence_period",
            ),
        ),
        migrations.AddIndex(
            model_name="websiteintelligencereport",
            index=models.Index(
                fields=["period_type", "-period_end"],
                name="analytics_intel_period_end_idx",
            ),
        ),
    ]
