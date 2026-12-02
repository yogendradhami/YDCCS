from django import forms
from django.conf import settings
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.models import Group, Permission, User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import LoginAttemptState
from .services import (
    LOGIN_LOCKOUT_THRESHOLD,
    find_user_for_login,
    identifier_digest,
    login_lock_state,
)
from .signals import SAFE_PERMISSION_APPS


def _configure_login_widgets(form):
    if "username" in form.fields:
        form.fields["username"].widget.attrs.update(
            {
                "class": form.fields["username"].widget.attrs.get(
                    "class",
                    "secure-login-input",
                ),
                "autocomplete": "username",
                "autocapitalize": "none",
                "spellcheck": "false",
            }
        )
    if "password" in form.fields:
        form.fields["password"].widget.attrs.update(
            {
                "class": form.fields["password"].widget.attrs.get(
                    "class",
                    "secure-login-input",
                ),
                "autocomplete": "current-password",
            }
        )


def _invalid_login_feedback(form):
    identifier = str(
        form.data.get(form.add_prefix("username"), "")
    ).strip()
    message = "Invalid username or password."
    if not identifier or not settings.LOGIN_LOCKOUT_ENABLED:
        return message

    user = find_user_for_login(identifier)
    canonical_identifier = user.get_username() if user else identifier
    _, lock_state = login_lock_state(canonical_identifier)
    if lock_state and lock_state.locked_until:
        retry_time = timezone.localtime(
            lock_state.locked_until
        ).strftime("%d %b %Y at %H:%M %Z")
        return (
            "Sign-in is temporarily unavailable after repeated failed "
            f"attempts. Try again after {retry_time}."
        )

    state = LoginAttemptState.objects.filter(
        identifier_hash=identifier_digest(canonical_identifier)
    ).first()
    failure_count = state.failure_count if state else 0
    remaining = max(0, LOGIN_LOCKOUT_THRESHOLD - failure_count)
    if remaining:
        attempt_word = (
            "attempt remains"
            if remaining == 1
            else "attempts remain"
        )
        return (
            "Invalid username or password. "
            f"{remaining} {attempt_word} before sign-in is "
            "temporarily locked for 30 minutes."
        )
    return message


def _clean_with_lockout_feedback(form, clean):
    try:
        return clean()
    except ValidationError as error:
        if "invalid_login" not in {item.code for item in error.error_list}:
            raise
        raise ValidationError(
            _invalid_login_feedback(form),
            code="invalid_login",
        ) from error


class LockoutAuthenticationForm(AuthenticationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _configure_login_widgets(self)

    def clean(self):
        return _clean_with_lockout_feedback(self, super().clean)


class AdminLockoutAuthenticationForm(AdminAuthenticationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _configure_login_widgets(self)

    def clean(self):
        return _clean_with_lockout_feedback(self, super().clean)


class ManagedUserCreateForm(forms.Form):
    email = forms.EmailField()
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150, required=False)
    password1 = forms.CharField(widget=forms.PasswordInput)
    password2 = forms.CharField(widget=forms.PasswordInput)
    position = forms.ModelChoiceField(queryset=Group.objects.none())

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        groups = Group.objects.order_by("name")
        if user and not user.is_superuser:
            groups = groups.exclude(name="Administrator").exclude(
                permissions__content_type__app_label="security",
                permissions__codename="manage_security_roles",
            ).distinct()
        self.fields["position"].queryset = groups

    def clean_email(self):
        email = self.cleaned_data["email"].strip().casefold()
        if User.objects.filter(email__iexact=email).exists() or User.objects.filter(
            username__iexact=email
        ).exists():
            raise ValidationError("An account already uses this email address.")
        return email

    def clean(self):
        cleaned = super().clean()
        password1 = cleaned.get("password1")
        password2 = cleaned.get("password2")
        if password1 and password2 and password1 != password2:
            self.add_error("password2", "The passwords do not match.")
        if password1:
            try:
                validate_password(password1)
            except ValidationError as error:
                self.add_error("password1", error)
        return cleaned


class ManagedUserUpdateForm(forms.Form):
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150, required=False)
    position = forms.ModelChoiceField(queryset=Group.objects.none())

    def __init__(self, *args, user=None, instance=None, **kwargs):
        super().__init__(*args, **kwargs)
        groups = Group.objects.order_by("name")
        if user and not user.is_superuser:
            groups = groups.exclude(name="Administrator").exclude(
                permissions__content_type__app_label="security",
                permissions__codename="manage_security_roles",
            ).distinct()
        self.fields["position"].queryset = groups
        if instance is not None and not self.is_bound:
            self.initial.update(
                {
                    "first_name": instance.first_name,
                    "last_name": instance.last_name,
                    "position": instance.groups.first(),
                }
            )


class PositionForm(forms.ModelForm):
    permissions = forms.ModelMultipleChoiceField(
        queryset=Permission.objects.none(),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )

    class Meta:
        model = Group
        fields = ["name", "permissions"]

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        permissions = (
            Permission.objects.select_related("content_type")
            .filter(content_type__app_label__in=SAFE_PERMISSION_APPS)
            .exclude(content_type__app_label__in=["auth", "admin"])
            .order_by("content_type__app_label", "codename")
        )
        if user and not user.is_superuser:
            permissions = permissions.exclude(codename="manage_security_roles")
        self.fields["permissions"].queryset = permissions


def position_has_dashboard_access(group):
    return group.permissions.filter(
        content_type__app_label="security",
        codename="access_dashboard",
    ).exists()

