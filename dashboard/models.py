# ==========================================================
# File: dashboard/models.py
# Purpose:
# - Company settings used throughout the website
# - Activity log for tracking important CRM actions
# ==========================================================

import uuid

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import models

COMPANY_SETTINGS_CACHE_KEY = "dashboard.company_settings"


def site_image_upload_path(instance, filename):
    """Generate upload path for site images."""
    return f"site_images/{instance.name}/{filename}"


class CompanySettings(models.Model):
    """
    Global company settings.
    Only one record should normally exist.
    """

    # ======================================================
    # Business Information
    # ======================================================

    business_name = models.CharField(
        max_length=255, default="YD Commercial Cleaning Services"
    )

    abn = models.CharField(max_length=50, blank=True)

    phone = models.CharField(max_length=50, blank=True)

    email = models.EmailField(blank=True)

    website = models.URLField(blank=True)

    address = models.TextField(blank=True)

    # ======================================================
    # Branding
    # ======================================================

    logo = models.ImageField(upload_to="company/", blank=True, null=True)

    favicon = models.ImageField(upload_to="company/", blank=True, null=True)

    # ======================================================
    # Social Media
    # ======================================================

    facebook_url = models.URLField(blank=True)
    instagram_url = models.URLField(blank=True)
    linkedin_url = models.URLField(blank=True)
    tiktok_url = models.URLField(blank=True)

    # ======================================================
    # Invoice Settings
    # ======================================================

    invoice_prefix = models.CharField(max_length=20, default="YD")

    gst_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=10.00)

    payment_terms_days = models.PositiveIntegerField(default=7)

    # ======================================================
    # Timestamps
    # ======================================================

    created_at = models.DateTimeField(auto_now_add=True)

    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        result = super().save(*args, **kwargs)
        try:
            cache.delete(COMPANY_SETTINGS_CACHE_KEY)
        except Exception:
            pass
        return result

    def delete(self, *args, **kwargs):
        result = super().delete(*args, **kwargs)
        try:
            cache.delete(COMPANY_SETTINGS_CACHE_KEY)
        except Exception:
            pass
        return result

    def __str__(self):
        return self.business_name


class ActivityLog(models.Model):
    """
    Tracks important CRM actions.
    Example:
    - Booking created
    - Invoice paid
    - Payroll generated
    - Leave approved
    - Settings updated
    """

    ACTION_TYPES = [
        ("booking", "Booking"),
        ("invoice", "Invoice"),
        ("customer", "Customer"),
        ("employee", "Employee"),
        ("payroll", "Payroll"),
        ("leave", "Leave"),
        ("roster", "Roster"),
        ("settings", "Settings"),
        ("system", "System"),
    ]

    # User who performed the action.
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)

    # Category of action.
    action_type = models.CharField(
        max_length=30, choices=ACTION_TYPES, default="system"
    )

    # Short title shown in activity table.
    title = models.CharField(max_length=200)

    # Longer explanation of the action.
    description = models.TextField(blank=True)

    # Time action happened.
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title


class OperationsAutomationEvent(models.Model):
    module = models.CharField(max_length=60, db_index=True)
    event = models.CharField(max_length=160)
    trigger = models.CharField(max_length=200)
    actor = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="operations_automation_events",
    )
    action_taken = models.TextField()
    result = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    idempotency_key = models.CharField(max_length=255, unique=True)
    occurred_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-occurred_at", "-pk"]

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise ValueError("Operations automation events are immutable.")
        if not self.idempotency_key:
            self.idempotency_key = uuid.uuid4().hex
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Operations automation events cannot be deleted.")

    def __str__(self):
        return self.event

# Email Log
# Tracks emails sent from the CRM Email Center.
# ==========================================================


class EmailLog(models.Model):
    EMAIL_TYPES = [
        ("invoice_reminder", "Invoice Reminder"),
        ("booking_reminder", "Booking Reminder"),
        ("quote_followup", "Quote Follow-up"),
        ("contract_renewal", "Contract Renewal"),
        ("vip_campaign", "VIP Campaign"),
        ("system", "System"),
    ]

    sent_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)

    email_type = models.CharField(max_length=50, choices=EMAIL_TYPES, default="system")

    recipient_name = models.CharField(max_length=150)
    recipient_email = models.EmailField()
    subject = models.CharField(max_length=255)
    related_object = models.CharField(max_length=150, blank=True)

    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-sent_at"]

    def __str__(self):
        return f"{self.subject} → {self.recipient_email}"

# Review Request Log
# Tracks Google review request emails sent to customers.
# ==========================================================


class ReviewRequestLog(models.Model):
    booking = models.OneToOneField(
        "bookings.Booking", on_delete=models.CASCADE, related_name="review_request_log"
    )

    sent_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)

    sent_count = models.PositiveIntegerField(default=0)

    last_sent_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Review request for booking #{self.booking.id}"


class CampaignLog(models.Model):
    CAMPAIGN_TYPES = [
        ("vip", "VIP Customer Campaign"),
        ("inactive", "Inactive Customer Campaign"),
        ("review", "Review Follow-up Campaign"),
    ]

    sent_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)

    campaign_type = models.CharField(max_length=50, choices=CAMPAIGN_TYPES)

    title = models.CharField(max_length=200)
    recipients_count = models.PositiveIntegerField(default=0)

    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-sent_at"]

    def __str__(self):
        return f"{self.title} - {self.recipients_count} recipients"


# ==========================================================
# Equipment Inventory
# ==========================================================


class Equipment(models.Model):

    CONDITION_CHOICES = [
        ("excellent", "Excellent"),
        ("good", "Good"),
        ("fair", "Fair"),
        ("repair", "Needs Repair"),
        ("retired", "Retired"),
    ]

    name = models.CharField(max_length=200)

    serial_number = models.CharField(max_length=100, blank=True)

    purchase_date = models.DateField(null=True, blank=True)

    purchase_cost = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    assigned_employee = models.ForeignKey(
        "employees.Employee", on_delete=models.SET_NULL, null=True, blank=True
    )

    condition = models.CharField(
        max_length=20, choices=CONDITION_CHOICES, default="good"
    )

    next_service_date = models.DateField(null=True, blank=True)

    notes = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


# ==========================================================
# Careers / Applications
# ==========================================================


class CareerApplication(models.Model):
    full_name = models.CharField(max_length=200)
    email = models.EmailField()
    phone = models.CharField(max_length=50, blank=True)
    cover_letter = models.TextField(blank=True)
    resume = models.FileField(upload_to="careers/resumes/", blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    # New recruitment fields
    POSITION_CHOICES = [
        ("residential_cleaner", "Residential Cleaner"),
        ("commercial_cleaner", "Commercial Cleaner"),
        ("specialist_cleaner", "Specialist Cleaner"),
        ("team_leader", "Cleaning Team Leader"),
        ("general_application", "General Application"),
    ]

    EMPLOYMENT_CHOICES = [
        ("casual", "Casual"),
        ("part_time", "Part-time"),
        ("full_time", "Full-time"),
        ("contractor", "Contractor"),
    ]

    WORK_RIGHTS_CHOICES = [
        ("citizen", "Australian Citizen"),
        ("permanent_resident", "Permanent Resident"),
        ("visa_holder", "Visa Holder"),
        ("other", "Other"),
    ]

    STATUS_CHOICES = [
        ("new", "New"),
        ("reviewing", "Reviewing"),
        ("shortlisted", "Shortlisted"),
        ("interview", "Interview"),
        ("hired", "Hired"),
        ("rejected", "Rejected"),
        ("no_vacancy", "No vacancy available"),
    ]

    position = models.CharField(
        max_length=40, choices=POSITION_CHOICES, default="general_application"
    )

    employment_type = models.CharField(
        max_length=20, choices=EMPLOYMENT_CHOICES, blank=True
    )

    address = models.TextField(blank=True)
    suburb = models.CharField(max_length=150, blank=True)

    date_of_birth = models.DateField(null=True, blank=True)

    work_rights = models.CharField(
        max_length=30, choices=WORK_RIGHTS_CHOICES, blank=True
    )

    work_rights_details = models.CharField(max_length=250, blank=True)

    has_drivers_license = models.BooleanField(default=False)
    has_vehicle = models.BooleanField(default=False)

    years_cleaning_experience = models.PositiveIntegerField(null=True, blank=True)

    previous_cleaning_experience = models.TextField(blank=True)
    skills = models.TextField(blank=True)

    availability_days = models.TextField(blank=True)
    availability_hours = models.TextField(blank=True)
    preferred_start_date = models.DateField(null=True, blank=True)

    reference_name = models.CharField(max_length=200, blank=True)
    reference_phone = models.CharField(max_length=50, blank=True)
    reference_relationship = models.CharField(max_length=100, blank=True)

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="new")

    admin_notes = models.TextField(blank=True)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        try:
            pos = dict(self.POSITION_CHOICES).get(self.position, "Applicant")
        except Exception:
            pos = "Applicant"
        return f"{self.full_name} - {pos}"

class CleaningSupply(models.Model):

    UNIT_CHOICES = [
        ("bottle", "Bottle"),
        ("litre", "Litre"),
        ("box", "Box"),
        ("pack", "Pack"),
        ("piece", "Piece"),
        ("roll", "Roll"),
    ]

    name = models.CharField(max_length=200)

    category = models.CharField(max_length=100, blank=True)

    current_stock = models.PositiveIntegerField(default=0)
    minimum_stock = models.PositiveIntegerField(default=5)

    unit = models.CharField(max_length=30, choices=UNIT_CHOICES, default="piece")

    unit_cost = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    supplier_name = models.CharField(max_length=150, blank=True)

    notes = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def is_low_stock(self):
        return self.current_stock <= self.minimum_stock

    def total_value(self):
        return self.current_stock * self.unit_cost

    def __str__(self):
        return self.name


# ==========================================================
# Purchase Orders
# ==========================================================


class PurchaseOrder(models.Model):

    STATUS_CHOICES = [
        ("draft", "Draft"),
        ("ordered", "Ordered"),
        ("received", "Received"),
        ("cancelled", "Cancelled"),
    ]

    supply = models.ForeignKey("dashboard.CleaningSupply", on_delete=models.CASCADE)

    supplier_name = models.CharField(max_length=150)

    quantity = models.PositiveIntegerField()

    quantity_received = models.PositiveIntegerField(default=0)

    unit_cost = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft")

    order_date = models.DateField(auto_now_add=True)
    expected_delivery_date = models.DateField(null=True, blank=True)

    notes = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(quantity_received__lte=models.F("quantity")),
                name="purchase_order_received_lte_ordered",
            ),
        ]

    def total_cost(self):
        return self.quantity * self.unit_cost

    @property
    def quantity_remaining(self):
        return max(0, self.quantity - self.quantity_received)

    def __str__(self):
        return f"PO #{self.id}"


class GoodsReceipt(models.Model):
    purchase_order = models.ForeignKey(
        PurchaseOrder,
        on_delete=models.PROTECT,
        related_name="goods_receipts",
    )
    received_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name="goods_receipts",
    )
    idempotency_key = models.UUIDField(unique=True)
    notes = models.TextField(blank=True)
    received_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-received_at", "-pk"]

    def __str__(self):
        return f"Goods receipt #{self.pk} for PO #{self.purchase_order_id}"


class GoodsReceiptItem(models.Model):
    receipt = models.ForeignKey(
        GoodsReceipt,
        on_delete=models.PROTECT,
        related_name="items",
    )
    purchase_order = models.ForeignKey(
        PurchaseOrder,
        on_delete=models.PROTECT,
        related_name="receipt_items",
    )
    quantity = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["receipt", "purchase_order"],
                name="unique_purchase_order_per_goods_receipt",
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0),
                name="goods_receipt_positive_quantity",
            ),
        ]


class EquipmentAllocation(models.Model):
    equipment = models.ForeignKey(
        "dashboard.Equipment",
        on_delete=models.PROTECT,
        related_name="allocations",
    )
    employee = models.ForeignKey(
        "employees.Employee",
        on_delete=models.PROTECT,
        related_name="equipment_allocations",
    )
    request_item = models.OneToOneField(
        "employees.SupplyRequestItem",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="equipment_allocation",
    )
    issued_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="equipment_allocations_issued",
    )
    received_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="equipment_allocations_received",
    )
    issued_at = models.DateTimeField(auto_now_add=True)
    returned_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="equipment_allocations_returned",
    )
    returned_at = models.DateTimeField(null=True, blank=True)
    return_notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-issued_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["equipment"],
                condition=models.Q(returned_at__isnull=True),
                name="one_active_equipment_allocation",
            ),
        ]

    @property
    def is_active(self):
        return self.returned_at is None

    def __str__(self):
        return f"{self.equipment.name} allocated to {self.employee.full_name}"


class InventoryMovement(models.Model):
    class MovementType(models.TextChoices):
        OPENING = "opening", "Opening balance"
        RECEIPT = "receipt", "Goods received"
        ISSUE = "issue", "Issued"
        RETURN = "return", "Returned"
        ADJUSTMENT = "adjustment", "Adjustment"
        REVERSAL = "reversal", "Reversal"

    supply = models.ForeignKey(
        CleaningSupply,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="movements",
    )
    equipment = models.ForeignKey(
        Equipment,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="movements",
    )
    movement_type = models.CharField(max_length=16, choices=MovementType.choices)
    quantity_delta = models.IntegerField()
    balance_before = models.PositiveIntegerField(null=True, blank=True)
    balance_after = models.PositiveIntegerField(null=True, blank=True)
    request_item = models.ForeignKey(
        "employees.SupplyRequestItem",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="inventory_movements",
    )
    goods_receipt = models.ForeignKey(
        GoodsReceipt,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="inventory_movements",
    )
    equipment_allocation = models.ForeignKey(
        EquipmentAllocation,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="inventory_movements",
    )
    reversed_movement = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="reversal_movements",
    )
    idempotency_key = models.UUIDField(unique=True)
    actor = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="inventory_movements",
    )
    employee = models.ForeignKey(
        "employees.Employee",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="inventory_movements",
    )
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(supply__isnull=False, equipment__isnull=True)
                    | models.Q(supply__isnull=True, equipment__isnull=False)
                ),
                name="inventory_movement_one_asset",
            ),
            models.CheckConstraint(
                condition=~models.Q(quantity_delta=0),
                name="inventory_movement_nonzero_delta",
            ),
            models.UniqueConstraint(
                fields=["reversed_movement"],
                condition=models.Q(
                    movement_type="reversal",
                    reversed_movement__isnull=False,
                ),
                name="inventory_movement_single_reversal",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise ValueError("Inventory movement records are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Inventory movement records cannot be deleted.")

    def __str__(self):
        asset = self.supply or self.equipment
        return f"{self.get_movement_type_display()}: {asset} ({self.quantity_delta:+})"


class Supplier(models.Model):
    name = models.CharField(max_length=200)
    contact_person = models.CharField(max_length=150, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=50, blank=True)
    address = models.TextField(blank=True)
    abn = models.CharField(max_length=50, blank=True)
    website = models.URLField(blank=True)
    active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class Vehicle(models.Model):

    STATUS_CHOICES = [
        ("active", "Active"),
        ("maintenance", "Maintenance"),
        ("inactive", "Inactive"),
    ]

    vehicle_name = models.CharField(max_length=150)

    registration_number = models.CharField(max_length=50, unique=True)

    make = models.CharField(max_length=100, blank=True)

    model = models.CharField(max_length=100, blank=True)

    year = models.PositiveIntegerField(null=True, blank=True)

    assigned_employee = models.ForeignKey(
        "employees.Employee", on_delete=models.SET_NULL, null=True, blank=True
    )

    insurance_expiry = models.DateField(null=True, blank=True)

    registration_expiry = models.DateField(null=True, blank=True)

    service_due_date = models.DateField(null=True, blank=True)

    odometer = models.PositiveIntegerField(default=0)

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="active")

    notes = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.vehicle_name} ({self.registration_number})"


class MaintenanceHistory(models.Model):

    # Duplicate block removed (fields/methods already defined above)

    ASSET_TYPE_CHOICES = [
        ("vehicle", "Vehicle"),
        ("equipment", "Equipment"),
    ]

    asset_type = models.CharField(max_length=20, choices=ASSET_TYPE_CHOICES)

    asset_name = models.CharField(max_length=200)

    maintenance_date = models.DateField()

    next_service_date = models.DateField(null=True, blank=True)

    cost = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    performed_by = models.CharField(max_length=200, blank=True)

    description = models.TextField()

    notes = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.asset_name} - {self.maintenance_date}"


class SiteImage(models.Model):
    """Store images used across the site (hero banners, backgrounds, etc.)"""

    title = models.CharField(max_length=200)
    category = models.CharField(
        max_length=50,
        choices=[
            ("hero", "Hero / Homepage"),
            ("blog", "Blog Post"),
            ("service", "Service Page"),
            ("company", "Company / Logo"),
            ("team", "Team / Staff"),
            ("other", "Other"),
        ],
        default="other",
    )

    image = models.ImageField(upload_to=site_image_upload_path)
    description = models.TextField(blank=True)
    alt_text = models.CharField(max_length=255, blank=True)

    @property
    def name(self):
        return self.title
    # Keep `uploaded_at` to match existing migration (0014_siteimage.py)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    @property
    def created_at(self):
        return self.uploaded_at
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name
