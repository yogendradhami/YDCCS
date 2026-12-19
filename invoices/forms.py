from decimal import Decimal

from django import forms
from django.forms import formset_factory

from .models import Invoice


class InvoiceWorkOrderForm(forms.Form):
    description = forms.CharField(
        label="Work order",
        max_length=255,
        widget=forms.TextInput(
            attrs={"placeholder": "e.g. Office cleaning or Carpet cleaning"}
        ),
    )
    price = forms.DecimalField(
        label="Price before GST",
        min_value=0,
        max_digits=10,
        decimal_places=2,
        widget=forms.NumberInput(attrs={"step": "0.01", "min": "0"}),
    )
    DELETE = forms.BooleanField(required=False, widget=forms.HiddenInput)


InvoiceWorkOrderFormSet = formset_factory(
    InvoiceWorkOrderForm,
    extra=1,
    can_delete=True,
    min_num=1,
    validate_min=True,
)


class InvoiceForm(forms.ModelForm):
    gst_rate = forms.DecimalField(
        label="GST rate (%)",
        required=False,
        min_value=Decimal("0.00"),
        max_value=Decimal("100.00"),
        max_digits=5,
        decimal_places=2,
        widget=forms.NumberInput(
            attrs={
                "class": "form-control",
                "step": "0.01",
                "min": "0",
                "max": "100",
            }
        ),
    )
    discount_type = forms.ChoiceField(
        choices=Invoice.DISCOUNT_TYPE_CHOICES,
        required=False,
        widget=forms.Select(attrs={"class": "form-control"}),
    )
    discount_value = forms.DecimalField(
        required=False,
        min_value=Decimal("0.00"),
        max_digits=10,
        decimal_places=2,
        widget=forms.NumberInput(
            attrs={
                "class": "form-control",
                "step": "0.01",
                "min": "0",
            }
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.initial["discount_value"] = (
                self.instance.discount_value
                if self.instance.discount_value is not None
                else self.instance.discount_amount
            )
        else:
            self.initial.setdefault("discount_type", "amount")
            self.initial.setdefault("discount_value", Decimal("0.00"))

    class Meta:

        model = Invoice

        fields = [
            "booking",
            "issue_date",
            "due_date",
            "description",
            "amount",
            "discount_type",
            "discount_value",
            "gst_rate",
            "status",
            "notes",
        ]

        widgets = {

            "booking": forms.Select(
                attrs={
                    "class": "form-control",
                }
            ),

            "issue_date": forms.DateInput(
                attrs={
                    "class": "form-control",
                    "type": "date",
                }
            ),

            "due_date": forms.DateInput(
                attrs={
                    "class": "form-control",
                    "type": "date",
                }
            ),

            "description": forms.Textarea(
                attrs={
                    "class": "form-control",
                    "rows": 4,
                    "placeholder": (
                        "Describe the cleaning service or work "
                        "included in this invoice."
                    ),
                }
            ),

            "amount": forms.NumberInput(
                attrs={
                    "class": "form-control",
                    "step": "0.01",
                    "min": "0.01",
                    "placeholder": "Amount before GST",
                }
            ),

            "status": forms.Select(
                attrs={
                    "class": "form-control",
                }
            ),

            "notes": forms.Textarea(
                attrs={
                    "class": "form-control",
                    "rows": 3,
                    "placeholder": (
                        "Internal invoice notes."
                    ),
                }
            ),
        }


    def clean_amount(self):

        amount = self.cleaned_data.get("amount")

        if amount is None:
            raise forms.ValidationError(
                "Invoice amount is required."
            )

        if amount <= 0:
            raise forms.ValidationError(
                "Invoice amount must be greater than $0."
            )

        return amount


    def clean(self):
        cleaned_data = super().clean()

        if "gst_rate" not in self.data:
            cleaned_data["gst_rate"] = (
                self.instance.gst_rate if self.instance.pk else Decimal("10.00")
            )
        elif "gst_rate" not in self.errors and cleaned_data.get("gst_rate") is None:
            self.add_error("gst_rate", "Enter a GST rate.")

        if "discount_type" not in self.data or not cleaned_data.get("discount_type"):
            cleaned_data["discount_type"] = (
                self.instance.discount_type if self.instance.pk else "amount"
            )

        if "discount_value" not in self.data:
            if self.instance.pk:
                cleaned_data["discount_value"] = (
                    self.instance.discount_value
                    if self.instance.discount_value is not None
                    else self.instance.discount_amount
                )
            else:
                cleaned_data["discount_value"] = Decimal("0.00")
        elif cleaned_data.get("discount_value") is None:
            cleaned_data["discount_value"] = Decimal("0.00")

        discount_type = cleaned_data.get("discount_type")
        discount_value = cleaned_data.get("discount_value")
        if (
            discount_type == "percentage"
            and discount_value is not None
            and discount_value > Decimal("100.00")
        ):
            self.add_error("discount_value", "Percentage discount cannot exceed 100%.")

        issue_date = cleaned_data.get("issue_date")
        due_date = cleaned_data.get("due_date")

        if issue_date and due_date:

            if due_date < issue_date:

                self.add_error(
                    "due_date",
                    "Due date cannot be before the issue date.",
                )

        return cleaned_data

    def validate_discount_for_subtotal(self, subtotal):
        if (
            self.cleaned_data.get("discount_type") == "amount"
            and self.cleaned_data.get("discount_value", Decimal("0.00")) > subtotal
        ):
            self.add_error(
                "discount_value",
                "Fixed discount cannot exceed the invoice subtotal.",
            )
            return False
        return True