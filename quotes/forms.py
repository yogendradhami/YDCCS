from django import forms
from django.conf import settings
import requests
import re

from .models import QuoteRequest


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleImageField(forms.ImageField):
    widget = MultipleFileInput

    def clean(self, data, initial=None):
        if not data:
            return []

        if isinstance(data, (list, tuple)):
            return [
                super(MultipleImageField, self).clean(file, initial) for file in data
            ]

        return [super().clean(data, initial)]


class QuoteRequestForm(forms.ModelForm):
    MAX_PROPERTY_IMAGES = 6
    MAX_PROPERTY_IMAGE_SIZE = 15 * 1024 * 1024
    MAX_PROPERTY_IMAGE_TOTAL_SIZE = 60 * 1024 * 1024

    workflow_key = forms.CharField(
        required=False,
        widget=forms.HiddenInput(),
    )

    full_address = forms.CharField(
        required=True,
        max_length=255,
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "placeholder": "Street address, suburb and postcode",
                "autocomplete": "street-address",
            }
        ),
    )
    suburb_postcode = forms.CharField(
        required=False,
        widget=forms.HiddenInput(),
    )
    preferred_contact = forms.ChoiceField(
        required=True,
        choices=[
            ("", "Choose how we should contact you"),
            *QuoteRequest.PREFERRED_CONTACT_CHOICES,
        ],
        widget=forms.Select(attrs={"class": "form-control"}),
    )

    g_recaptcha_response = forms.CharField(
        required=False,
        widget=forms.HiddenInput(),
    )

    property_images = MultipleImageField(
        required=False,
        widget=MultipleFileInput(
            attrs={
                "class": "form-control",
                "multiple": True,
                "accept": "image/*",
            }
        ),
    )

    def __init__(self, *args, **kwargs):
        self.request = kwargs.pop("request", None)
        super().__init__(*args, **kwargs)
        self.auto_id = "id_quick_quote_%s"
        self.recaptcha_site_key = getattr(settings, "RECAPTCHA_SITE_KEY", "")

    class Meta:
        model = QuoteRequest
        fields = [
            "name",
            "email",
            "phone",
            "property_type",
            "full_address",
            "suburb_postcode",
            "preferred_contact",
            "preferred_date",
            "message",
            "window_cleaning",
            "carpet_shampooing",
            "grout_cleaning",
            "upholstery_cleaning",
            "laundry_service",
            "bedrooms",
            "bathrooms",
            "lead_source",
        ]

        widgets = {
            "name": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "Your name",
                }
            ),
            "email": forms.EmailInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "your@email.com",
                }
            ),
            "phone": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "0233 222 333",
                }
            ),
            "property_type": forms.Select(
                attrs={
                    "class": "form-control",
                }
            ),
            "suburb_postcode": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "e.g., Adelaide 5000",
                }
            ),
            "preferred_date": forms.DateInput(
                attrs={
                    "class": "form-control",
                    "type": "date",
                }
            ),
            "full_address": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "Street address, suburb and postcode",
                    "autocomplete": "street-address",
                }
            ),
            "message": forms.Textarea(
                attrs={
                    "class": "form-control",
                    "placeholder": "Tell us more about your cleaning needs...",
                    "rows": 4,
                }
            ),
            "window_cleaning": forms.CheckboxInput(
                attrs={
                    "class": "form-check-input",
                }
            ),
            "carpet_shampooing": forms.CheckboxInput(
                attrs={
                    "class": "form-check-input",
                }
            ),
            "grout_cleaning": forms.CheckboxInput(
                attrs={
                    "class": "form-check-input",
                }
            ),
            "upholstery_cleaning": forms.CheckboxInput(
                attrs={
                    "class": "form-check-input",
                }
            ),
            "laundry_service": forms.CheckboxInput(
                attrs={
                    "class": "form-check-input",
                }
            ),
        }

    def clean_property_type(self):
        value = self.cleaned_data.get("property_type")
        if not value:
            raise forms.ValidationError("Please select a property type.")
        return value

    def clean_property_images(self):
        images = self.cleaned_data.get("property_images", [])
        if len(images) > self.MAX_PROPERTY_IMAGES:
            raise forms.ValidationError(
                f"Choose no more than {self.MAX_PROPERTY_IMAGES} property photos."
            )

        for image in images:
            if image.size > self.MAX_PROPERTY_IMAGE_SIZE:
                raise forms.ValidationError(
                    "Each property photo must be 15 MB or smaller."
                )
        if sum(image.size for image in images) > self.MAX_PROPERTY_IMAGE_TOTAL_SIZE:
            raise forms.ValidationError(
                "Property photos must total 60 MB or less."
            )
        return images

    def clean(self):
        cleaned_data = super().clean()

        secret_key = getattr(settings, "RECAPTCHA_SECRET_KEY", "")
        site_key = getattr(settings, "RECAPTCHA_SITE_KEY", "")

        # If reCAPTCHA is not configured, skip validation
        if not secret_key or not site_key:
            return cleaned_data

        token = None

        if self.request is not None:
            token = (
                self.request.POST.get("g-recaptcha-response")
                or self.request.POST.get("g_recaptcha_response")
            )

        if not token:
            token = (
                self.data.get("g-recaptcha-response")
                or self.data.get("g_recaptcha_response")
            )

        # If no token provided, raise validation error
        if not token:
            raise forms.ValidationError(
                "Security verification failed. Please complete the form and try again."
            )

        # For localhost testing, allow localhost-test-token to bypass reCAPTCHA verification
        if (
            token == "localhost-test-token"
            and self.request is not None
            and (
                self.request.META.get("REMOTE_ADDR") in {"127.0.0.1", "::1"}
                or self.request.get_host().split(":", 1)[0] == "localhost"
            )
        ):
            return cleaned_data

        try:
            response = requests.post(
                "https://www.google.com/recaptcha/api/siteverify",
                data={
                    "secret": secret_key,
                    "response": token,
                    "remoteip": (
                        self.request.META.get("REMOTE_ADDR")
                        if self.request
                        else None
                    ),
                },
                timeout=10,
            )

            response.raise_for_status()
            result = response.json()

        except requests.RequestException as e:
            raise forms.ValidationError(
                "Security verification service unavailable. Please try again."
            )

        if not result.get("success"):
            raise forms.ValidationError(
                "Security verification failed. Please try again."
            )

        score = result.get("score", 0)

        # Accept score of 0.3 or higher for quote submissions
        if score < 0.3:
            raise forms.ValidationError(
                "Your submission was flagged as suspicious. Please try again."
            )

        action = result.get("action")

        if action != "quote_submit":
            raise forms.ValidationError(
                "Security verification failed. Please try again."
            )

        return cleaned_data

class QuickQuoteForm(forms.ModelForm):
    """Short lead-capture form for high-conversion website placements."""

    workflow_key = forms.CharField(required=False, widget=forms.HiddenInput())
    full_address = forms.CharField(
        required=True,
        max_length=255,
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "placeholder": "Street address, suburb and postcode",
                "autocomplete": "street-address",
            }
        ),
    )
    suburb_postcode = forms.CharField(
        required=False,
        widget=forms.HiddenInput(),
    )
    preferred_contact = forms.ChoiceField(
        required=True,
        choices=[
            ("", "Choose how we should contact you"),
            *QuoteRequest.PREFERRED_CONTACT_CHOICES,
        ],
        widget=forms.Select(attrs={"class": "form-control"}),
    )
    message = forms.CharField(
        required=False,
        max_length=2000,
        widget=forms.Textarea(attrs={
            "class": "form-control",
            "placeholder": "Share any details or special requests...",
            "rows": 3,
            "maxlength": 2000,
        }),
    )

    service = forms.ChoiceField(
        required=True,
        choices=[
            ("commercial-cleaning", "Commercial Cleaning"),
            ("office-cleaning", "Office Cleaning"),
            ("medical-cleaning", "Medical Cleaning"),
            ("house-cleaning", "House Cleaning"),
            ("regular-house-cleaning", "Regular House Cleaning"),
            ("end-of-lease-cleaning", "End of Lease Cleaning"),
            ("bond-cleaning", "Bond Cleaning"),
            ("exit-cleaning", "Exit Cleaning"),
            ("inspection-cleaning", "Inspection Cleaning"),
            ("move-in-cleaning", "Move-In Cleaning"),
            ("move-out-cleaning", "Move-Out Cleaning"),
            ("deep-cleaning", "Deep Cleaning"),
            ("carpet-cleaning", "Carpet Cleaning"),
            ("carpet-steam-cleaning", "Carpet Steam Cleaning"),
            ("window-cleaning", "Window Cleaning"),
            ("pressure-washing", "Pressure Washing"),
            ("oven-cleaning", "Oven Cleaning"),
            ("standard-bathroom-cleaning", "Bathroom Cleaning"),
            ("kitchen-deep-cleaning", "Kitchen Deep Cleaning"),
            ("post-construction-cleaning", "Post-Construction Cleaning"),
            ("builders-cleaning", "Builders Cleaning"),
            ("spring-cleaning", "Spring Cleaning"),
            ("kitchen-cleaning", "Kitchen Cleaning"),
            ("eco-friendly-cleaning", "Eco-Friendly Cleaning"),
            ("emergency-cleaning", "Emergency Cleaning"),
            ("other", "Other Cleaning Service"),
        ],
        widget=forms.Select(attrs={"class": "form-control"}),
    )

    g_recaptcha_response = forms.CharField(
        required=False,
        widget=forms.HiddenInput(),
    )

    class Meta:
        model = QuoteRequest
        fields = [
            "name",
            "email",
            "phone",
            "property_type",
            "full_address",
            "suburb_postcode",
            "preferred_contact",
            "message",
        ]
        widgets = {
            "name": forms.TextInput(attrs={
                "class": "form-control",
                "placeholder": "Your name",
                "autocomplete": "name",
            }),
            "email": forms.EmailInput(attrs={
                "class": "form-control",
                "placeholder": "you@example.com",
                "autocomplete": "email",
            }),
            "phone": forms.TextInput(attrs={
                "class": "form-control",
                "placeholder": "0430 049 865",
                "autocomplete": "tel",
            }),
            "property_type": forms.Select(attrs={
                "class": "form-control",
            }),
            "full_address": forms.TextInput(attrs={
                "class": "form-control",
                "placeholder": "Street address, suburb and postcode",
                "autocomplete": "street-address",
            }),
            "preferred_contact": forms.Select(attrs={
                "class": "form-control",
            }),
            "suburb_postcode": forms.TextInput(attrs={
                "class": "form-control",
                "placeholder": "e.g. Norwood 5067",
                "autocomplete": "postal-code",
            }),
        }

    def __init__(self, *args, **kwargs):
        self.request = kwargs.pop("request", None)
        super().__init__(*args, **kwargs)
        self.recaptcha_site_key = getattr(settings, "RECAPTCHA_SITE_KEY", "")

    def clean_phone(self):
        phone = self.cleaned_data["phone"].strip()
        digits = re.sub(r"\D", "", phone)
        if not 8 <= len(digits) <= 15:
            raise forms.ValidationError("Enter a valid phone number.")
        return phone

    def clean(self):
        cleaned_data = super().clean()

        secret_key = getattr(settings, "RECAPTCHA_SECRET_KEY", "")
        site_key = getattr(settings, "RECAPTCHA_SITE_KEY", "")

        if not secret_key or not site_key:
            return cleaned_data

        token = None
        if self.request is not None:
            token = (
                self.request.POST.get("g-recaptcha-response")
                or self.request.POST.get("g_recaptcha_response")
            )
        if not token:
            token = (
                self.data.get("g-recaptcha-response")
                or self.data.get("g_recaptcha_response")
            )

        if not token:
            raise forms.ValidationError(
                "Security verification failed. Please try again."
            )

        if (
            token == "localhost-test-token"
            and self.request is not None
            and (
                self.request.META.get("REMOTE_ADDR") in {"127.0.0.1", "::1"}
                or self.request.get_host().split(":", 1)[0] == "localhost"
            )
        ):
            return cleaned_data

        try:
            response = requests.post(
                "https://www.google.com/recaptcha/api/siteverify",
                data={
                    "secret": secret_key,
                    "response": token,
                    "remoteip": (
                        self.request.META.get("REMOTE_ADDR")
                        if self.request else None
                    ),
                },
                timeout=10,
            )
            response.raise_for_status()
            result = response.json()
        except requests.RequestException:
            raise forms.ValidationError(
                "Security verification service unavailable. Please try again."
            )

        if not result.get("success"):
            raise forms.ValidationError(
                "Security verification failed. Please try again."
            )

        if result.get("score", 0) < 0.3:
            raise forms.ValidationError(
                "Your submission was flagged as suspicious. Please try again."
            )

        action = result.get("action")
        if action and action != "quick_quote_submit":
            raise forms.ValidationError(
                "Security verification failed. Please try again."
            )

        return cleaned_data

    def save(self, commit=True):
        quote = super().save(commit=False)
        quote.lead_source = "website"
        quote.message = (
            f"Quick quote enquiry. Requested service: "
            f"{self.cleaned_data.get('service', 'Other Cleaning Service')}"
        )
        customer_message = self.cleaned_data.get("message", "").strip()
        if customer_message:
            quote.message += f"\n\nCustomer message:\n{customer_message}"
        quote.bedrooms = 1
        quote.bathrooms = 1
        quote.estimated_price = 0
        if commit:
            quote.save()
        return quote
