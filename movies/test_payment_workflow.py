
from datetime import timedelta
from decimal import Decimal
import json
import hmac
import hashlib

from django.test import override_settings
from django.test import TestCase
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone
from datetime import timedelta
from movies.views import mark_payment_failed

from movies.models import (
    Movie,
    Theater,
    Seat,
    Booking,
    BookingSeat,
    Payment,
)
from unittest.mock import patch

from movies.models import TicketEmailOutbox


class PaymentCancellationTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            username="payment_test_user",
            password="testpassword123",
        )

        self.client.force_login(self.user)

        self.movie = Movie.objects.create(
            name="Payment Test Movie",
            image="test_movie.jpg",
        )

        self.theater = Theater.objects.create(
            name="Payment Test Theater",
            movie=self.movie,
            time=timezone.now(),
            city="Nashik",
            ticket_price=Decimal("200.00"),
        )

        self.seat = Seat.objects.create(
            theater=self.theater,
            seat_number="A1",
            is_booked=True,
        )

        self.booking = Booking.objects.create(
            user=self.user,
            movie=self.movie,
            theater=self.theater,
            booking_reference="PAYCANCELTEST01",
            status="PENDING",
            reserved_until=timezone.now() + timedelta(minutes=10),
        )

        BookingSeat.objects.create(
            booking=self.booking,
            seat=self.seat,
        )

    def create_payment(self, status):
        return Payment.objects.create(
            booking=self.booking,
            razorpay_order_id="order_cancel_test",
            amount=Decimal("200.00"),
            currency="INR",
            status=status,
        )

    def test_pending_payment_cancellation_releases_seat(self):
        payment = self.create_payment("CREATED")

        response = self.client.post(
            reverse("cancel_payment", args=[self.booking.id])
        )

        self.booking.refresh_from_db()
        self.seat.refresh_from_db()
        payment.refresh_from_db()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.booking.status, "CANCELLED")
        self.assertEqual(payment.status, "CANCELLED")
        self.assertFalse(self.seat.is_booked)
        self.assertFalse(
            BookingSeat.objects.filter(
                booking=self.booking
            ).exists()
        )

    def test_captured_payment_must_not_release_seat(self):
        payment = self.create_payment("CAPTURED")

        payment.razorpay_payment_id = "pay_captured_test"
        payment.save()

        response = self.client.post(
            reverse("cancel_payment", args=[self.booking.id])
        )

        self.booking.refresh_from_db()
        self.seat.refresh_from_db()
        payment.refresh_from_db()

        self.assertEqual(response.status_code, 302)

        # A captured payment must not be cancelled
        # or have its booking seats released.
        self.assertEqual(payment.status, "CAPTURED")
        self.assertEqual(self.booking.status, "PENDING")
        self.assertTrue(self.seat.is_booked)
        self.assertTrue(
            BookingSeat.objects.filter(
                booking=self.booking
            ).exists()
        )

class PaymentVerificationTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            username="verify_test_user",
            password="testpassword123",
        )

        self.client.force_login(self.user)

        self.movie = Movie.objects.create(
            name="Verification Test Movie",
            image="verification_movie.jpg",
        )

        self.theater = Theater.objects.create(
            name="Verification Test Theater",
            movie=self.movie,
            time=timezone.now(),
            city="Nashik",
            ticket_price=Decimal("200.00"),
        )

        self.seat = Seat.objects.create(
            theater=self.theater,
            seat_number="B1",
            is_booked=True,
        )

        self.booking = Booking.objects.create(
            user=self.user,
            movie=self.movie,
            theater=self.theater,
            booking_reference="PAYVERIFYTEST01",
            status="PENDING",
            reserved_until=timezone.now() + timedelta(minutes=15),
        )

        BookingSeat.objects.create(
            booking=self.booking,
            seat=self.seat,
        )

        self.payment = Payment.objects.create(
            booking=self.booking,
            razorpay_order_id="order_verify_test",
            amount=Decimal("200.00"),
            currency="INR",
            status="CREATED",
        )

        self.payment_data = {
            "razorpay_payment_id": "pay_verify_test",
            "razorpay_order_id": "order_verify_test",
            "razorpay_signature": "valid_test_signature",
        }

        self.razorpay_response = {
            "id": "pay_verify_test",
            "order_id": "order_verify_test",
            "amount": 20000,
            "currency": "INR",
            "status": "captured",
            "method": "card",
        }

    @patch("movies.views.generate_ticket_and_send_email.delay")
    @patch("movies.views.client")
    def test_successful_payment_confirms_booking(
        self, mock_client, mock_ticket
    ):
        mock_client.payment.fetch.return_value = (
            self.razorpay_response
        )

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse("verify_payment"),
                self.payment_data,
            )

        self.booking.refresh_from_db()
        self.payment.refresh_from_db()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.booking.status, "CONFIRMED")
        self.assertEqual(self.payment.status, "CAPTURED")
        self.assertEqual(
            self.booking.payment_reference,
            "pay_verify_test",
        )

        self.assertTrue(
            TicketEmailOutbox.objects.filter(
                booking=self.booking
            ).exists()
        )

        mock_client.utility.verify_payment_signature.assert_called_once()
        mock_ticket.assert_called_once_with(self.booking.id)

    @patch("movies.views.client")
    def test_invalid_signature_does_not_confirm_booking(
        self, mock_client
    ):
        mock_client.utility.verify_payment_signature.side_effect = (
            Exception("Invalid signature")
        )

        response = self.client.post(
            reverse("verify_payment"),
            self.payment_data,
        )

        self.booking.refresh_from_db()
        self.payment.refresh_from_db()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.booking.status, "PENDING")
        self.assertEqual(self.payment.status, "CREATED")

        mock_client.payment.fetch.assert_not_called()

    @patch("movies.views.client")
    def test_incorrect_amount_does_not_confirm_booking(
        self, mock_client
    ):
        wrong_amount_response = self.razorpay_response.copy()
        wrong_amount_response["amount"] = 10000

        mock_client.payment.fetch.return_value = (
            wrong_amount_response
        )

        response = self.client.post(
            reverse("verify_payment"),
            self.payment_data,
        )

        self.booking.refresh_from_db()
        self.payment.refresh_from_db()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.booking.status, "PENDING")
        self.assertEqual(self.payment.status, "CREATED")

    @patch("movies.views.generate_ticket_and_send_email.delay")
    @patch("movies.views.client")
    def test_duplicate_confirmation_does_not_generate_duplicate_ticket(
        self, mock_client, mock_ticket
    ):
        mock_client.payment.fetch.return_value = (
            self.razorpay_response
        )

        with self.captureOnCommitCallbacks(execute=True):
            first_response = self.client.post(
                reverse("verify_payment"),
                self.payment_data,
            )

            second_response = self.client.post(
                reverse("verify_payment"),
                self.payment_data,
            )

        self.booking.refresh_from_db()
        self.payment.refresh_from_db()

        self.assertEqual(first_response.status_code, 302)
        self.assertEqual(second_response.status_code, 302)

        self.assertEqual(self.booking.status, "CONFIRMED")
        self.assertEqual(self.payment.status, "CAPTURED")

        self.assertEqual(
            Payment.objects.filter(
                booking=self.booking
            ).count(),
            1,
        )

        mock_ticket.assert_called_once_with(self.booking.id)

        # Second request should return before contacting Razorpay.
        self.assertEqual(
            mock_client.payment.fetch.call_count,
            1,
        )

class PaymentFailureAndRetryTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            username="failure_retry_user",
            password="testpassword123",
        )

        self.client.force_login(self.user)

        self.movie = Movie.objects.create(
            name="Failure Retry Movie",
            image="retry_movie.jpg",
        )

        self.theater = Theater.objects.create(
            name="Retry Theater",
            movie=self.movie,
            time=timezone.now(),
            city="Nashik",
            ticket_price=Decimal("200.00"),
        )

        self.seat = Seat.objects.create(
            theater=self.theater,
            seat_number="C1",
            is_booked=True,
        )

        self.booking = Booking.objects.create(
            user=self.user,
            movie=self.movie,
            theater=self.theater,
            booking_reference="RETRYTEST001",
            status="PENDING",
            reserved_until=timezone.now() + timedelta(minutes=15),
        )

        BookingSeat.objects.create(
            booking=self.booking,
            seat=self.seat,
        )

        self.payment = Payment.objects.create(
            booking=self.booking,
            razorpay_order_id="order_retry_first",
            amount=Decimal("200.00"),
            currency="INR",
            status="CREATED",
        )

    def test_failed_payment_keeps_seats_until_reservation_expires(self):
        mark_payment_failed(
            self.payment,
            "Insufficient funds",
        )

        self.payment.refresh_from_db()
        self.booking.refresh_from_db()
        self.seat.refresh_from_db()

        self.assertEqual(self.payment.status, "FAILED")
        self.assertEqual(self.booking.status, "PENDING")
        self.assertTrue(self.seat.is_booked)
        self.assertTrue(
            BookingSeat.objects.filter(
                booking=self.booking
            ).exists()
        )

    def test_expired_failed_payment_releases_seats(self):
        self.booking.reserved_until = (
            timezone.now() - timedelta(minutes=1)
        )
        self.booking.save(update_fields=["reserved_until"])

        mark_payment_failed(
            self.payment,
            "Payment failed after reservation expiry",
        )

        self.payment.refresh_from_db()
        self.booking.refresh_from_db()
        self.seat.refresh_from_db()

        self.assertEqual(self.payment.status, "FAILED")
        self.assertEqual(self.booking.status, "EXPIRED")
        self.assertFalse(self.seat.is_booked)
        self.assertFalse(
            BookingSeat.objects.filter(
                booking=self.booking
            ).exists()
        )

    @patch("movies.views.release_expired_bookings")
    @patch("movies.views.create_razorpay_order_for_booking")
    def test_retry_creates_new_payment_attempt(
        self,
        mock_create_order,
        mock_release_expired,
    ):
        self.payment.status = "FAILED"
        self.payment.failure_reason = "Previous attempt failed"
        self.payment.save()

        new_payment = Payment(
            booking=self.booking,
            razorpay_order_id="order_retry_second",
            amount=Decimal("200.00"),
            currency="INR",
            status="CREATED",
        )

        def create_new_order(booking):
            new_payment.save()
            return new_payment, {"id": "order_retry_second"}

        mock_create_order.side_effect = create_new_order

        response = self.client.get(
            reverse("retry_payment", args=[self.booking.id])
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "movies/payment.html")

        self.assertEqual(
            Payment.objects.filter(
                booking=self.booking
            ).count(),
            2,
        )

        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "FAILED")

        self.assertEqual(
            Payment.objects.get(
                razorpay_order_id="order_retry_second"
            ).status,
            "CREATED",
        )

        mock_create_order.assert_called_once()
        mock_release_expired.assert_called_once()

    @patch("movies.views.release_expired_bookings")
    @patch("movies.views.create_razorpay_order_for_booking")
    def test_expired_booking_cannot_retry_payment(
        self,
        mock_create_order,
        mock_release_expired,
    ):
        self.booking.reserved_until = (
            timezone.now() - timedelta(minutes=1)
        )
        self.booking.save(update_fields=["reserved_until"])

        response = self.client.get(
            reverse("retry_payment", args=[self.booking.id])
        )

        self.booking.refresh_from_db()
        self.seat.refresh_from_db()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.booking.status, "EXPIRED")
        self.assertFalse(self.seat.is_booked)

        self.assertFalse(
            BookingSeat.objects.filter(
                booking=self.booking
            ).exists()
        )

        mock_create_order.assert_not_called()

@override_settings(RAZORPAY_WEBHOOK_SECRET="webhook_test_secret")
class RazorpayWebhookTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            username="webhook_test_user",
            password="testpassword123",
        )

        self.movie = Movie.objects.create(
            name="Webhook Test Movie",
            image="webhook_movie.jpg",
        )

        self.theater = Theater.objects.create(
            name="Webhook Test Theater",
            movie=self.movie,
            time=timezone.now(),
            city="Nashik",
            ticket_price=Decimal("200.00"),
        )

        self.seat = Seat.objects.create(
            theater=self.theater,
            seat_number="D1",
            is_booked=True,
        )

        self.booking = Booking.objects.create(
            user=self.user,
            movie=self.movie,
            theater=self.theater,
            booking_reference="WEBHOOKTEST01",
            status="PENDING",
            reserved_until=timezone.now() + timedelta(minutes=15),
        )

        BookingSeat.objects.create(
            booking=self.booking,
            seat=self.seat,
        )

        self.payment = Payment.objects.create(
            booking=self.booking,
            razorpay_order_id="order_webhook_test",
            amount=Decimal("200.00"),
            currency="INR",
            status="CREATED",
        )

    def make_payload(
        self,
        event="payment.captured",
        payment_status="captured",
    ):
        return {
            "event": event,
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_webhook_test",
                        "order_id": "order_webhook_test",
                        "status": payment_status,
                        "amount": 20000,
                        "currency": "INR",
                        "method": "card",
                        "error_description": "Insufficient funds",
                    }
                }
            },
        }

    def post_webhook(self, payload, valid_signature=True):
        raw_body = json.dumps(payload).encode("utf-8")

        signature = hmac.new(
            b"webhook_test_secret",
            raw_body,
            hashlib.sha256,
        ).hexdigest()

        if not valid_signature:
            signature = "invalid_signature"

        return self.client.post(
            reverse("razorpay_webhook"),
            data=raw_body,
            content_type="application/json",
            HTTP_X_RAZORPAY_SIGNATURE=signature,
        )

    def test_invalid_webhook_signature_is_rejected(self):
        response = self.post_webhook(
            self.make_payload(),
            valid_signature=False,
        )

        self.booking.refresh_from_db()
        self.payment.refresh_from_db()

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.booking.status, "PENDING")
        self.assertEqual(self.payment.status, "CREATED")

    @patch("movies.views.generate_ticket_and_send_email.delay")
    def test_valid_captured_webhook_confirms_booking(
        self,
        mock_ticket,
    ):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.post_webhook(
                self.make_payload()
            )

        self.booking.refresh_from_db()
        self.payment.refresh_from_db()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.booking.status, "CONFIRMED")
        self.assertEqual(self.payment.status, "CAPTURED")
        self.assertEqual(
            self.booking.payment_reference,
            "pay_webhook_test",
        )

        self.assertTrue(
            TicketEmailOutbox.objects.filter(
                booking=self.booking
            ).exists()
        )

        mock_ticket.assert_called_once_with(self.booking.id)

    @patch("movies.views.generate_ticket_and_send_email.delay")
    def test_duplicate_captured_webhook_does_not_duplicate_ticket(
        self,
        mock_ticket,
    ):
        with self.captureOnCommitCallbacks(execute=True):
            first_response = self.post_webhook(
                self.make_payload()
            )

            second_response = self.post_webhook(
                self.make_payload()
            )

        self.booking.refresh_from_db()
        self.payment.refresh_from_db()

        self.assertEqual(first_response.status_code, 200)
        self.assertEqual(second_response.status_code, 200)

        self.assertEqual(self.booking.status, "CONFIRMED")
        self.assertEqual(self.payment.status, "CAPTURED")

        self.assertEqual(
            Payment.objects.filter(
                booking=self.booking
            ).count(),
            1,
        )

        self.assertEqual(
            TicketEmailOutbox.objects.filter(
                booking=self.booking
            ).count(),
            1,
        )

        mock_ticket.assert_called_once_with(self.booking.id)

    def test_failed_webhook_marks_payment_failed(self):
        payload = self.make_payload(
            event="payment.failed",
            payment_status="failed",
        )

        response = self.post_webhook(payload)

        self.booking.refresh_from_db()
        self.payment.refresh_from_db()
        self.seat.refresh_from_db()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.payment.status, "FAILED")
        self.assertEqual(
            self.payment.failure_reason,
            "Insufficient funds",
        )

        self.assertEqual(self.booking.status, "PENDING")
        self.assertTrue(self.seat.is_booked)

    def test_failed_webhook_does_not_downgrade_captured_payment(self):
        self.payment.status = "CAPTURED"
        self.payment.razorpay_payment_id = "pay_webhook_test"
        self.payment.save()

        self.booking.status = "CONFIRMED"
        self.booking.payment_reference = "pay_webhook_test"
        self.booking.save()

        payload = self.make_payload(
            event="payment.failed",
            payment_status="failed",
        )

        response = self.post_webhook(payload)

        self.payment.refresh_from_db()
        self.booking.refresh_from_db()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.payment.status, "CAPTURED")
        self.assertEqual(self.booking.status, "CONFIRMED")

class BookingPaymentHistoryTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            username="history_test_user",
            password="testpassword123",
        )

        self.client.force_login(self.user)

        self.movie = Movie.objects.create(
            name="History Test Movie",
            image="history_movie.jpg",
        )

        self.theater = Theater.objects.create(
            name="History Test Theater",
            movie=self.movie,
            time=timezone.now(),
            city="Nashik",
            ticket_price=Decimal("200.00"),
        )

        self.seat = Seat.objects.create(
            theater=self.theater,
            seat_number="E1",
            is_booked=True,
        )

        self.booking = Booking.objects.create(
            user=self.user,
            movie=self.movie,
            theater=self.theater,
            booking_reference="HISTORYTEST001",
            status="PENDING",
            reserved_until=timezone.now() + timedelta(minutes=15),
        )

        BookingSeat.objects.create(
            booking=self.booking,
            seat=self.seat,
        )

    def test_user_can_view_own_booking_and_payment_history(self):
        Payment.objects.create(
            booking=self.booking,
            razorpay_order_id="order_history_failed",
            razorpay_payment_id="pay_history_failed",
            amount=Decimal("200.00"),
            currency="INR",
            status="FAILED",
            failure_reason="Insufficient funds",
        )

        Payment.objects.create(
            booking=self.booking,
            razorpay_order_id="order_history_retry",
            amount=Decimal("200.00"),
            currency="INR",
            status="CREATED",
        )

        response = self.client.get(
            reverse("booking_history")
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(
            response,
            "movies/booking_history.html",
        )

        self.assertEqual(
            len(response.context["booking_data"]),
            1,
        )

        item = response.context["booking_data"][0]

        self.assertEqual(
            item["booking"].id,
            self.booking.id,
        )

        self.assertIn("E1", item["seat_numbers"])
        self.assertEqual(len(item["payment_history"]), 2)

        self.assertContains(response, "HISTORYTEST001")
        self.assertContains(response, "order_history_failed")
        self.assertContains(response, "order_history_retry")
        self.assertContains(response, "Insufficient funds")

    def test_user_cannot_see_another_users_booking(self):
        another_user = User.objects.create_user(
            username="another_history_user",
            password="testpassword123",
        )

        another_booking = Booking.objects.create(
            user=another_user,
            movie=self.movie,
            theater=self.theater,
            booking_reference="OTHERUSERBOOKING01",
            status="PENDING",
            reserved_until=timezone.now() + timedelta(minutes=15),
        )

        response = self.client.get(
            reverse("booking_history")
        )

        self.assertEqual(response.status_code, 200)

        booking_ids = [
            item["booking"].id
            for item in response.context["booking_data"]
        ]

        self.assertIn(self.booking.id, booking_ids)
        self.assertNotIn(another_booking.id, booking_ids)

        self.assertContains(response, "HISTORYTEST001")
        self.assertNotContains(response, "OTHERUSERBOOKING01")

    def test_booking_without_payment_shows_empty_payment_history(self):
        response = self.client.get(
            reverse("booking_history")
        )

        self.assertEqual(response.status_code, 200)

        item = response.context["booking_data"][0]

        self.assertEqual(item["payment_history"], [])
        self.assertIsNone(item["payment"])

        self.assertContains(
            response,
            "No payment attempts found for this booking.",
        )
