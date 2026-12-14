from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from django.core.management.base import BaseCommand, CommandError

from analytics.periodic_intelligence import generate_periodic_report


ADELAIDE_TZ = ZoneInfo("Australia/Adelaide")


class Command(BaseCommand):
    help = (
        "Generate or refresh completed weekly and monthly website "
        "intelligence reports."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--period",
            choices=("weekly", "monthly", "both"),
            default="both",
            help="Report period to generate (default: both).",
        )
        parser.add_argument(
            "--as-of",
            dest="as_of",
            help=(
                "Reference Adelaide-local date in YYYY-MM-DD format; "
                "defaults to today."
            ),
        )

    def handle(self, *args, **options):
        report_date = options["as_of"]
        if report_date:
            try:
                as_of = date.fromisoformat(report_date)
            except ValueError as exc:
                raise CommandError("--as-of must be a valid YYYY-MM-DD date.") from exc
            now = datetime.combine(as_of, time.max, tzinfo=ADELAIDE_TZ)
        else:
            now = None

        periods = (
            ("weekly", "monthly")
            if options["period"] == "both"
            else (options["period"],)
        )
        for period_type in periods:
            report = generate_periodic_report(period_type, now=now)
            self.stdout.write(self.style.SUCCESS(
                f"{period_type.title()} report saved for "
                f"{report.period_start} to {report.period_end}."
            ))
