# Create your tests here.
from django.contrib.auth.models import User
from django.urls import reverse
from django.test import TestCase

from core.test_utils import grant_dashboard_permissions
from .models import Customer
from .services import resolve_customer


class CustomerServiceTests(TestCase):
	def test_full_address_includes_legacy_suburb_without_discarding_it(self):
		customer = Customer.objects.create(
			full_name="Address Customer",
			email="address@example.com",
			phone="0400",
			address="12 King Street",
			suburb_postcode="Adelaide 5000",
		)

		self.assertEqual(
			customer.full_address,
			"12 King Street, Adelaide 5000",
		)

	def test_authenticated_customer_takes_precedence(self):
		user = User.objects.create_user("customer", password="password")
		customer = Customer.objects.create(
			user=user, full_name="Customer", email="customer@example.com", phone="0400"
		)
		resolved, created = resolve_customer(
			user=user, email="other@example.com", create=True
		)
		self.assertEqual(resolved, customer)
		self.assertFalse(created)

	def test_email_lookup_is_normalized_and_reused(self):
		customer = Customer.objects.create(
			full_name="Customer", email="Customer@Example.com", phone="0400"
		)
		resolved, created = resolve_customer(email=" customer@example.com ")
		self.assertEqual(resolved, customer)
		self.assertFalse(created)

	def test_existing_customer_details_are_refreshed_when_email_is_reused(self):
		customer = Customer.objects.create(
			full_name="Old Name",
			email="customer@example.com",
			phone="0400",
			address="Old address",
			property_type="House",
			suburb_postcode="Old suburb",
		)

		resolved, created = resolve_customer(
			email=" CUSTOMER@example.com ",
			name="Updated Name",
			phone="0412345678",
			address="12 King Street",
			property_type="Office",
			suburb_postcode="Adelaide 5000",
			create=True,
		)

		self.assertEqual(resolved.pk, customer.pk)
		self.assertFalse(created)
		self.assertEqual(resolved.full_name, "Updated Name")
		self.assertEqual(resolved.phone, "0412345678")
		self.assertEqual(resolved.address, "12 King Street")
		self.assertEqual(resolved.property_type, "Office")
		self.assertEqual(resolved.suburb_postcode, "Adelaide 5000")

	def test_blank_customer_details_do_not_erase_existing_values(self):
		customer = Customer.objects.create(
			full_name="Existing Name",
			email="customer@example.com",
			phone="0400",
			address="12 King Street",
		)

		resolved, _ = resolve_customer(email="customer@example.com")

		self.assertEqual(resolved.pk, customer.pk)
		self.assertEqual(resolved.full_name, "Existing Name")
		self.assertEqual(resolved.phone, "0400")
		self.assertEqual(resolved.address, "12 King Street")

	def test_customer_is_created_only_when_requested(self):
		resolved, created = resolve_customer(email="new@example.com")
		self.assertIsNone(resolved)
		self.assertFalse(created)
		resolved, created = resolve_customer(
			email="new@example.com", name="New Customer", phone="0400", create=True
		)
		self.assertTrue(created)
		self.assertEqual(resolved.email, "new@example.com")

	def test_arbitrary_customer_id_is_not_an_input(self):
		resolved, created = resolve_customer(email="new@example.com", create=False)
		self.assertIsNone(resolved)
		self.assertFalse(created)

	def test_retry_resolution_does_not_duplicate(self):
		first, first_created = resolve_customer(
			email="retry@example.com", name="Retry", phone="0400", create=True
		)
		second, second_created = resolve_customer(
			email="retry@example.com", name="Retry", phone="0400", create=True
		)
		self.assertTrue(first_created)
		self.assertFalse(second_created)
		self.assertEqual(first.pk, second.pk)
		self.assertEqual(
			Customer.objects.filter(email__iexact="retry@example.com").count(),
			1,
		)


class CustomerDirectoryViewTests(TestCase):
	def test_directory_renders_customer_metrics_and_account_status_counts(self):
		user = User.objects.create_user("directory-customer", is_staff=True)
		grant_dashboard_permissions(user, "customers.view_customer")
		Customer.objects.create(
			user=user,
			full_name="Linked Customer",
			email="linked@example.com",
			phone="0400",
			jobs_completed=3,
			total_revenue="450.50",
		)
		Customer.objects.create(
			full_name="Unlinked Customer",
			email="unlinked@example.com",
			phone="0401",
			jobs_completed=2,
			total_revenue="125.00",
		)
		self.client.force_login(user)

		response = self.client.get(reverse("customer_list"))

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.context["customer_count"], 2)
		self.assertEqual(response.context["linked_customer_count"], 1)
		self.assertEqual(response.context["unlinked_customer_count"], 1)
		self.assertEqual(response.context["customer_jobs_total"], 5)
		self.assertEqual(response.context["customer_revenue_total"], 575.5)

	def test_edit_page_renders_customer_profile_sections(self):
		user = User.objects.create_user("customer-editor", is_staff=True)
		grant_dashboard_permissions(
			user,
			"customers.view_customer",
			"customers.change_customer",
		)
		customer = Customer.objects.create(
			full_name="Edit Customer",
			email="edit@example.com",
			phone="0402",
		)
		self.client.force_login(user)

		response = self.client.get(reverse("edit_customer", args=[customer.pk]))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, "Customer details")
		self.assertContains(response, "Service profile")
		self.assertContains(response, "Internal notes")

	def test_staff_without_customer_permissions_is_denied(self):
		user = User.objects.create_user("unauthorized-customer-viewer", is_staff=True)
		self.client.force_login(user)

		response = self.client.get(reverse("customer_list"))

		self.assertEqual(response.status_code, 403)
