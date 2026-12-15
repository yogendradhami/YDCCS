from django import forms

from .models import Customer


class CustomerForm(forms.ModelForm):
    class Meta:
        model = Customer

        fields = [
            "user",
            "full_name",
            "email",
            "phone",
            "address",
            "property_type",
            "notes",
            "jobs_completed",
            "total_revenue",
        ]

        widgets = {
            "user": forms.Select(attrs={"class": "form-control"}),
            "full_name": forms.TextInput(attrs={"class": "form-control"}),
            "email": forms.EmailInput(attrs={"class": "form-control"}),
            "phone": forms.TextInput(attrs={"class": "form-control"}),
            "address": forms.TextInput(attrs={"class": "form-control"}),
            "property_type": forms.TextInput(attrs={"class": "form-control"}),
            "notes": forms.Textarea(attrs={"class": "form-control", "rows": 4}),
            "jobs_completed": forms.NumberInput(attrs={"class": "form-control"}),
            "total_revenue": forms.NumberInput(
                attrs={"class": "form-control", "step": "0.01"}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["address"].label = "Full address"


class MarketingSignupForm(forms.Form):
    email = forms.EmailField(
        required=True,
        widget=forms.EmailInput(
            attrs={
                "class": "form-control",
                "placeholder": "Enter your email address",
                "autocomplete": "email",
            }
        ),
    )

    consent = forms.BooleanField(
        required=True,
        label="I agree to receive promotional emails from YD Commercial Cleaning Services.",
        widget=forms.CheckboxInput(
            attrs={
                "class": "newsletter-consent-checkbox",
            }
        ),
    )

    def clean_email(self):
        return self.cleaned_data["email"].strip().lower()