
import tempfile
from decimal import Decimal
from datetime import timedelta
from django.urls import reverse
import smtplib
from datetime import timedelta
from movies.views import release_expired_bookings
from unittest.mock import patch
from django.test import TestCase, override_settings
from django.contrib.auth.models import User
from django.core import mail
from django.utils import timezone
from celery.exceptions import Retry
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.http import HttpResponse
from django.utils import timezone
from django.urls import reverse
from movies.models import (
    Movie,
    Theater,
    Seat,
    Booking,
    BookingSeat,
    Payment,
)
from django.urls import reverse
from django.http import FileResponse

from movies.tasks import generate_ticket_and_send_email


class TicketGenerationTest(TestCase):

    # =====================================================
    # TEST SETUP
    # =====================================================

    def setUp(self):

        self.temp_dir = tempfile.TemporaryDirectory()

        self.storage_settings = override_settings(
            MEDIA_ROOT=self.temp_dir.name,
            EMAIL_BACKEND=(
                "django.core.mail.backends.locmem.EmailBackend"
            ),
            SITE_URL="http://testserver",
            STORAGES={
                "default": {
                    "BACKEND": (
                        "django.core.files.storage.FileSystemStorage"
                    ),
                },
                "staticfiles": {
                    "BACKEND": (
                        "django.contrib.staticfiles.storage.StaticFilesStorage"
                    ),
                },
            },
        )

        self.storage_settings.enable()

        self.addCleanup(self.storage_settings.disable)
        self.addCleanup(self.temp_dir.cleanup)

    # =====================================================
    # HELPER METHOD TO CREATE TEST BOOKING
    # =====================================================

    def create_test_booking(
        self,
        username,
        email,
        booking_reference,
        payment_reference,
        seat_number,
    ):

        # Create user.
        user = User.objects.create_user(
            username=username,
            email=email,
            password="testpassword123",
        )

        # Create movie.
        movie = Movie.objects.create(
            name="Test Movie",
            image="test_movie.jpg",
        )

        # Create theater.
        theater = Theater.objects.create(
            name="Test Theater",
            movie=movie,
            time=timezone.now(),
            city="Nashik",
            ticket_price=Decimal("200.00"),
        )

        # Create seat.
        seat = Seat.objects.create(
            theater=theater,
            seat_number=seat_number,
        )

        # Create confirmed booking.
        booking = Booking.objects.create(
            user=user,
            movie=movie,
            theater=theater,
            booking_reference=booking_reference,
            payment_reference=payment_reference,
            status="CONFIRMED",
        )

        # Associate seat with booking.
        BookingSeat.objects.create(
            booking=booking,
            seat=seat,
        )

        # Create captured payment.
        Payment.objects.create(
            booking=booking,
            razorpay_order_id=f"order_{payment_reference}",
            razorpay_payment_id=payment_reference,
            amount=Decimal("200.00"),
            currency="INR",
            status="CAPTURED",
        )

        return booking

    # =====================================================
    # TEST 1: PDF GENERATION AND EMAIL
    # =====================================================

    def test_ticket_pdf_generation_and_email(self):

        booking = self.create_test_booking(
            username="testuser",
            email="test@example.com",
            booking_reference="TESTBOOKING001",
            payment_reference="pay_test_001",
            seat_number="A1",
        )

        # Execute Celery task locally.
        result = generate_ticket_and_send_email.apply(
            args=[booking.id],
            throw=True,
        )

        # Verify task result.
        self.assertTrue(result.successful())

        # Refresh booking.
        booking.refresh_from_db()

        # Verify PDF was saved.
        self.assertTrue(booking.ticket_pdf)

        self.assertTrue(
            booking.ticket_pdf.storage.exists(
                booking.ticket_pdf.name
            )
        )

        # Verify PDF content.
        with booking.ticket_pdf.open("rb") as pdf_file:
            pdf_content = pdf_file.read()

        self.assertTrue(
            pdf_content.startswith(b"%PDF")
        )

        # Verify email was sent.
        self.assertEqual(
            len(mail.outbox),
            1,
        )

        email = mail.outbox[0]

        self.assertEqual(
            email.to,
            ["test@example.com"],
        )

        # Verify PDF attachment.
        self.assertEqual(
            len(email.attachments),
            1,
        )

        attachment = email.attachments[0]

        self.assertEqual(
            attachment[0],
            booking.ticket_pdf.name.split("/")[-1],
        )

        self.assertEqual(
            attachment[2],
            "application/pdf",
        )

        self.assertTrue(
            attachment[1].startswith(b"%PDF")
        )


    # =====================================================
    # TEST 2: REUSE EXISTING TICKET PDF
    # WITHOUT SENDING DUPLICATE EMAIL
    # =====================================================

    def test_existing_ticket_pdf_is_reused(self):

        booking = self.create_test_booking(
            username="retryuser",
            email="retry@example.com",
            booking_reference="RETRYBOOKING001",
            payment_reference="pay_retry_001",
            seat_number="B1",
        )

        # First execution generates PDF and sends email.
        first_result = generate_ticket_and_send_email.apply(
            args=[booking.id],
            throw=True,
        )

        self.assertTrue(first_result.successful())

        booking.refresh_from_db()

        original_pdf_name = booking.ticket_pdf.name

        with booking.ticket_pdf.open("rb") as pdf_file:
            original_pdf_content = pdf_file.read()

        # Confirm the first email was sent.
        self.assertEqual(len(mail.outbox), 1)

        # Store the successful delivery attempt count.
        outbox = booking.ticket_email_outbox
        previous_attempts = outbox.attempts

        self.assertEqual(outbox.status, "SENT")

        # Clear the first email from the test outbox.
        mail.outbox.clear()

        # Second execution should reuse the PDF.
        # It must NOT send another email.
        second_result = generate_ticket_and_send_email.apply(
            args=[booking.id],
            throw=True,
        )

        self.assertTrue(second_result.successful())

        booking.refresh_from_db()

        with booking.ticket_pdf.open("rb") as pdf_file:
            reused_pdf_content = pdf_file.read()

        # Verify the same PDF file is reused.
        self.assertEqual(
            booking.ticket_pdf.name,
            original_pdf_name,
        )

        self.assertEqual(
            reused_pdf_content,
            original_pdf_content,
        )

        # Verify no duplicate email was sent.
        self.assertEqual(len(mail.outbox), 0)

        # Verify the outbox remains SENT.
        outbox = booking.ticket_email_outbox

        self.assertEqual(outbox.status, "SENT")

        # Verify no unnecessary delivery attempt was made.
        self.assertEqual(
            outbox.attempts,
            previous_attempts,
        )


    # =====================================================
    # TEST 3: AUTOMATIC EMAIL RETRY
    # =====================================================

    def test_email_failure_triggers_automatic_retry(self):

        booking = self.create_test_booking(
            username="retryfailureuser",
            email="retryfailure@example.com",
            booking_reference="EMAILRETRY001",
            payment_reference="pay_email_retry_001",
            seat_number="C1",
        )

        # Simulate a temporary email delivery failure.
        with patch(
            "django.core.mail.EmailMessage.send",
            side_effect=smtplib.SMTPException(
                "Temporary email delivery failure"
            ),
        ) as mocked_send:

            # Celery should request a retry.
            with self.assertRaises(Retry):
                generate_ticket_and_send_email.apply(
                    args=[booking.id],
                    throw=True,
                )

        # Confirm that the email sending was attempted.
        mocked_send.assert_called_once()

        # Confirm that the PDF was generated and saved.
        booking.refresh_from_db()

        self.assertTrue(booking.ticket_pdf)

        self.assertTrue(
            booking.ticket_pdf.storage.exists(
                booking.ticket_pdf.name
            )
        )

class TicketDownloadTest(TicketGenerationTest):

    def test_user_can_download_own_ticket(self):

        booking = self.create_test_booking(
            username="downloaduser",
            email="download@example.com",
            booking_reference="DOWNLOAD001",
            payment_reference="pay_download_001",
            seat_number="D1",
        )

        # Generate the PDF ticket.
        generate_ticket_and_send_email.apply(
            args=[booking.id],
            throw=True,
        )

        booking.refresh_from_db()

        self.client.login(
            username="downloaduser",
            password="testpassword123",
        )

        response = self.client.get(
            reverse(
                "download_ticket",
                kwargs={"booking_id": booking.id},
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response["Content-Disposition"].startswith("attachment"))
        self.assertIn(".pdf", response["Content-Disposition"])

        response.close()


    def test_user_cannot_download_another_users_ticket(self):

        booking = self.create_test_booking(
            username="owneruser",
            email="owner@example.com",
            booking_reference="OWNER001",
            payment_reference="pay_owner_001",
            seat_number="D2",
        )

        generate_ticket_and_send_email.apply(
            args=[booking.id],
            throw=True,
        )

        # Create a different user.
        User.objects.create_user(
            username="otheruser",
            email="other@example.com",
            password="testpassword123",
        )

        # Log in as the different user.
        login_success = self.client.login(
            username="otheruser",
            password="testpassword123",
        )

        self.assertTrue(login_success)

        # Try to download the owner's ticket.
        response = self.client.get(
            reverse(
                "download_ticket",
                kwargs={"booking_id": booking.id},
            )
        )

        # Access must be denied.
        self.assertEqual(response.status_code, 404)

class TicketDownloadTest(TicketGenerationTest):

    # =====================================================
    # TEST 1: SUCCESSFUL TICKET DOWNLOAD
    # =====================================================

    def test_user_can_download_own_ticket(self):

        booking = self.create_test_booking(
            username="downloaduser",
            email="download@example.com",
            booking_reference="DOWNLOAD001",
            payment_reference="pay_download_001",
            seat_number="C1",
        )

        # Generate the ticket PDF.
        generate_ticket_and_send_email.apply(
            args=[booking.id],
            throw=True,
        )

        booking.refresh_from_db()

        # Log in as the booking owner.
        self.client.login(
            username="downloaduser",
            password="testpassword123",
        )

        response = self.client.get(
            reverse(
                "download_ticket",
                args=[booking.id],
            )
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response["Content-Type"],
            "application/pdf",
        )

        self.assertIn(
            "DOWNLOAD001.pdf",
            response["Content-Disposition"],
        )

        response.close()

    # =====================================================
    # TEST 2: PREVENT ANOTHER USER'S DOWNLOAD
    # =====================================================

    def test_user_cannot_download_another_users_ticket(self):

        booking = self.create_test_booking(
            username="owneruser",
            email="owner@example.com",
            booking_reference="OWNER001",
            payment_reference="pay_owner_001",
            seat_number="C2",
        )

        # Generate the ticket PDF.
        generate_ticket_and_send_email.apply(
            args=[booking.id],
            throw=True,
        )

        # Create and log in as another user.
        User.objects.create_user(
            username="otheruser",
            email="other@example.com",
            password="testpassword123",
        )

        self.client.login(
            username="otheruser",
            password="testpassword123",
        )

        response = self.client.get(
            reverse(
                "download_ticket",
                args=[booking.id],
            )
        )

        self.assertEqual(response.status_code, 404)

    # =====================================================
    # TEST 3: PDF NOT AVAILABLE
    # =====================================================

    def test_download_fails_when_ticket_is_missing(self):

        booking = self.create_test_booking(
            username="missinguser",
            email="missing@example.com",
            booking_reference="MISSING001",
            payment_reference="pay_missing_001",
            seat_number="C3",
        )

        self.client.login(
            username="missinguser",
            password="testpassword123",
        )

        response = self.client.get(
            reverse(
                "download_ticket",
                args=[booking.id],
            )
        )

        self.assertEqual(response.status_code, 404)

    # =====================================================
    # TEST 4: LOGIN REQUIRED
    # =====================================================

    def test_anonymous_user_cannot_download_ticket(self):

        booking = self.create_test_booking(
            username="privateuser",
            email="private@example.com",
            booking_reference="PRIVATE001",
            payment_reference="pay_private_001",
            seat_number="C4",
        )

        response = self.client.get(
            reverse(
                "download_ticket",
                args=[booking.id],
            )
        )

        self.assertEqual(response.status_code, 302)

class ReservationExpiryTests(TestCase):

    def setUp(self):

        self.user = User.objects.create_user(
            username="reservationuser",
            password="testpassword123",
        )

        self.movie = Movie.objects.create(
            name="Reservation Test Movie",
            image="reservation_test.jpg",
        )

        self.theater = Theater.objects.create(
            name="Reservation Test Theater",
            movie=self.movie,
            time=timezone.now() + timedelta(days=1),
            city="Nashik",
            ticket_price=Decimal("200.00"),
        )

        self.seat = Seat.objects.create(
            theater=self.theater,
            seat_number="A1",
            is_booked=True,
        )

    def create_booking(self, status, reference, reserved_until):

        booking = Booking.objects.create(
            user=self.user,
            movie=self.movie,
            theater=self.theater,
            booking_reference=reference,
            status=status,
            reserved_until=reserved_until,
        )

        BookingSeat.objects.create(
            booking=booking,
            seat=self.seat,
        )

        return booking

    # Test 1: Expired pending reservation releases its seat.

    def test_expired_reservation_releases_seat(self):

        booking = self.create_booking(
            status="PENDING",
            reference="EXPIRYTEST001",
            reserved_until=timezone.now() - timedelta(minutes=1),
        )

        release_expired_bookings()

        booking.refresh_from_db()
        self.seat.refresh_from_db()

        self.assertEqual(booking.status, "EXPIRED")

        self.assertFalse(self.seat.is_booked)

        self.assertFalse(
            BookingSeat.objects.filter(
                booking=booking
            ).exists()
        )

    # Test 2: Confirmed bookings must never be released.

    def test_confirmed_booking_is_not_released(self):

        booking = self.create_booking(
            status="CONFIRMED",
            reference="CONFIRMEDTEST001",
            reserved_until=timezone.now() - timedelta(minutes=1),
        )

        release_expired_bookings()

        booking.refresh_from_db()
        self.seat.refresh_from_db()

        self.assertEqual(booking.status, "CONFIRMED")

        self.assertTrue(self.seat.is_booked)

        self.assertTrue(
            BookingSeat.objects.filter(
                booking=booking,
                seat=self.seat,
            ).exists()
        )

class LiveSeatAvailabilityTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            username="liveuser",
            password="testpassword123",
        )

        self.other_user = User.objects.create_user(
            username="otherliveuser",
            password="testpassword123",
        )

        self.movie = Movie.objects.create(
            name="Live Seat Test Movie",
            image="live_test.jpg",
        )

        self.theater = Theater.objects.create(
            name="Live Seat Test Theater",
            movie=self.movie,
            time=timezone.now() + timedelta(days=1),
            city="Nashik",
            ticket_price=Decimal("200.00"),
        )

        self.booked_seat = Seat.objects.create(
            theater=self.theater,
            seat_number="A1",
            is_booked=True,
        )

        self.reserved_seat = Seat.objects.create(
            theater=self.theater,
            seat_number="A2",
            is_booked=True,
        )

        self.expired_seat = Seat.objects.create(
            theater=self.theater,
            seat_number="A3",
            is_booked=True,
        )

        self.available_seat = Seat.objects.create(
            theater=self.theater,
            seat_number="A4",
            is_booked=False,
        )

        self.confirmed_booking = self.create_booking(
            self.user,
            self.booked_seat,
            "CONFIRMED",
            "LIVEBOOK001",
            timezone.now() + timedelta(minutes=2),
        )

        self.pending_booking = self.create_booking(
            self.other_user,
            self.reserved_seat,
            "PENDING",
            "LIVEBOOK002",
            timezone.now() + timedelta(minutes=2),
        )

        self.expired_booking = self.create_booking(
            self.other_user,
            self.expired_seat,
            "PENDING",
            "LIVEBOOK003",
            timezone.now() - timedelta(minutes=1),
        )

    def create_booking(
        self,
        user,
        seat,
        status,
        reference,
        reserved_until,
    ):
        booking = Booking.objects.create(
            user=user,
            movie=self.movie,
            theater=self.theater,
            booking_reference=reference,
            status=status,
            reserved_until=reserved_until,
        )

        BookingSeat.objects.create(
            booking=booking,
            seat=seat,
        )

        return booking

    def test_live_status_returns_all_three_statuses(self):
        self.client.force_login(self.user)

        response = self.client.get(
            reverse(
                "live_seat_status",
                args=[self.theater.id],
            )
        )

        self.assertEqual(response.status_code, 200)

        statuses = {
            item["id"]: item["status"]
            for item in response.json()["seats"]
        }

        self.assertEqual(
            statuses[self.booked_seat.id],
            "booked",
        )

        self.assertEqual(
            statuses[self.reserved_seat.id],
            "reserved",
        )

        self.assertEqual(
            statuses[self.expired_seat.id],
            "available",
        )

        self.assertEqual(
            statuses[self.available_seat.id],
            "available",
        )

        self.assertEqual(
            response["Cache-Control"],
            "no-store",
        )

    def test_editing_booking_excludes_own_reserved_seat(self):
        self.client.force_login(self.other_user)

        response = self.client.get(
            reverse(
                "live_seat_status",
                args=[self.theater.id],
            ),
            {"booking_id": self.pending_booking.id},
        )

        self.assertEqual(response.status_code, 200)

        statuses = {
            item["id"]: item["status"]
            for item in response.json()["seats"]
        }

        self.assertEqual(
            statuses[self.reserved_seat.id],
            "available",
        )

        self.assertEqual(
            statuses[self.booked_seat.id],
            "booked",
        )

    def test_user_cannot_access_another_users_booking(self):
        self.client.force_login(self.user)

        response = self.client.get(
            reverse(
                "live_seat_status",
                args=[self.theater.id],
            ),
            {"booking_id": self.pending_booking.id},
        )

        self.assertEqual(response.status_code, 404)

    def test_invalid_booking_id_returns_400(self):
        self.client.force_login(self.user)

        response = self.client.get(
            reverse(
                "live_seat_status",
                args=[self.theater.id],
            ),
            {"booking_id": "invalid"},
        )

        self.assertEqual(response.status_code, 400)

    def test_expired_booking_cannot_be_edited(self):
        self.client.force_login(self.other_user)

        response = self.client.get(
            reverse(
                "live_seat_status",
                args=[self.theater.id],
            ),
            {"booking_id": self.expired_booking.id},
        )

        self.assertEqual(response.status_code, 400)

class SeatModificationTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            username="seatmodifyuser",
            password="testpassword123",
        )

        self.other_user = User.objects.create_user(
            username="seatmodifyother",
            password="testpassword123",
        )

        self.movie = Movie.objects.create(
            name="Seat Modification Movie",
            image="seat_modify.jpg",
        )

        self.theater = Theater.objects.create(
            name="Seat Modification Theater",
            movie=self.movie,
            time=timezone.now() + timedelta(days=1),
            city="Nashik",
            ticket_price=Decimal("200.00"),
        )

        self.old_seat = Seat.objects.create(
            theater=self.theater,
            seat_number="A1",
            is_booked=True,
        )

        self.new_seat = Seat.objects.create(
            theater=self.theater,
            seat_number="A2",
            is_booked=False,
        )

        self.reserved_seat = Seat.objects.create(
            theater=self.theater,
            seat_number="A3",
            is_booked=True,
        )

        self.booked_seat = Seat.objects.create(
            theater=self.theater,
            seat_number="A4",
            is_booked=True,
        )

        self.booking = self.create_booking(
            user=self.user,
            reference="MODIFYBOOK001",
            status="PENDING",
            reserved_until=timezone.now() + timedelta(minutes=2),
            seats=[self.old_seat],
        )

        self.client.force_login(self.user)

    def create_booking(
        self,
        user,
        reference,
        status,
        reserved_until,
        seats,
    ):
        booking = Booking.objects.create(
            user=user,
            movie=self.movie,
            theater=self.theater,
            booking_reference=reference,
            status=status,
            reserved_until=reserved_until,
        )

        for seat in seats:
            BookingSeat.objects.create(
                booking=booking,
                seat=seat,
            )

        return booking

    def create_payment(
        self,
        booking,
        order_id,
        status="CREATED",
    ):
        return Payment.objects.create(
            booking=booking,
            razorpay_order_id=order_id,
            amount=Decimal("200.00"),
            currency="INR",
            status=status,
        )

    def fake_create_razorpay_order(self, booking):
        payment = self.create_payment(
            booking,
            "NEW_ORDER_" + booking.booking_reference,
        )

        return payment, {
            "id": payment.razorpay_order_id,
        }

    def change_seats_url(self):
        return reverse(
            "change_seats",
            args=[self.booking.id],
        )

    @patch("movies.views.render")
    @patch("movies.views.create_razorpay_order_for_booking")
    def test_successfully_changes_seats(
        self,
        mock_create_order,
        mock_render,
    ):
        mock_create_order.side_effect = self.fake_create_razorpay_order
        mock_render.return_value = HttpResponse("Mock payment page")

        old_payment = self.create_payment(
            self.booking,
            "OLD_ORDER_001",
            status="CREATED",
        )

        response = self.client.post(
            self.change_seats_url(),
            {"seats": [str(self.new_seat.id)]},
        )

        self.assertEqual(response.status_code, 200)

        self.assertTrue(
            BookingSeat.objects.filter(
                booking=self.booking,
                seat=self.new_seat,
            ).exists()
        )

        self.assertFalse(
            BookingSeat.objects.filter(
                booking=self.booking,
                seat=self.old_seat,
            ).exists()
        )

        self.old_seat.refresh_from_db()
        self.new_seat.refresh_from_db()
        old_payment.refresh_from_db()

        self.assertFalse(self.old_seat.is_booked)
        self.assertTrue(self.new_seat.is_booked)

        self.assertEqual(old_payment.status, "CANCELLED")

        self.assertIn(
            "Superseded",
            old_payment.failure_reason,
        )

        mock_create_order.assert_called_once()

    def test_cannot_select_another_users_reserved_seat(self):
        other_booking = self.create_booking(
            user=self.other_user,
            reference="MODIFYBOOK002",
            status="PENDING",
            reserved_until=timezone.now() + timedelta(minutes=2),
            seats=[self.reserved_seat],
        )

        response = self.client.post(
            self.change_seats_url(),
            {"seats": [str(self.reserved_seat.id)]},
        )

        self.assertEqual(response.status_code, 302)

        self.assertTrue(
            BookingSeat.objects.filter(
                booking=self.booking,
                seat=self.old_seat,
            ).exists()
        )

        self.assertTrue(
            BookingSeat.objects.filter(
                booking=other_booking,
                seat=self.reserved_seat,
            ).exists()
        )

    def test_cannot_select_already_booked_seat(self):
        confirmed_booking = self.create_booking(
            user=self.other_user,
            reference="MODIFYBOOK003",
            status="CONFIRMED",
            reserved_until=timezone.now() + timedelta(minutes=2),
            seats=[self.booked_seat],
        )

        response = self.client.post(
            self.change_seats_url(),
            {"seats": [str(self.booked_seat.id)]},
        )

        self.assertEqual(response.status_code, 302)

        self.assertTrue(
            BookingSeat.objects.filter(
                booking=self.booking,
                seat=self.old_seat,
            ).exists()
        )

        self.assertTrue(
            BookingSeat.objects.filter(
                booking=confirmed_booking,
                seat=self.booked_seat,
            ).exists()
        )

    def test_duplicate_seat_selection_is_rejected(self):
        response = self.client.post(
            self.change_seats_url(),
            {
                "seats": [
                    str(self.new_seat.id),
                    str(self.new_seat.id),
                ]
            },
        )

        self.assertEqual(response.status_code, 302)

        self.assertTrue(
            BookingSeat.objects.filter(
                booking=self.booking,
                seat=self.old_seat,
            ).exists()
        )

        self.assertFalse(
            BookingSeat.objects.filter(
                booking=self.booking,
                seat=self.new_seat,
            ).exists()
        )

    def test_empty_seat_selection_is_rejected(self):
        response = self.client.post(
            self.change_seats_url(),
            {"seats": []},
        )

        self.assertEqual(response.status_code, 302)

        self.assertTrue(
            BookingSeat.objects.filter(
                booking=self.booking,
                seat=self.old_seat,
            ).exists()
        )

    def test_confirmed_booking_cannot_be_modified(self):
        self.booking.status = "CONFIRMED"
        self.booking.save(update_fields=["status"])

        response = self.client.post(
            self.change_seats_url(),
            {"seats": [str(self.new_seat.id)]},
        )

        self.assertEqual(response.status_code, 302)

        self.assertTrue(
            BookingSeat.objects.filter(
                booking=self.booking,
                seat=self.old_seat,
            ).exists()
        )

    def test_captured_payment_prevents_seat_changes(self):
        self.create_payment(
            self.booking,
            "CAPTURED_ORDER_001",
            status="CAPTURED",
        )

        response = self.client.post(
            self.change_seats_url(),
            {"seats": [str(self.new_seat.id)]},
        )

        self.assertEqual(response.status_code, 302)

        self.assertTrue(
            BookingSeat.objects.filter(
                booking=self.booking,
                seat=self.old_seat,
            ).exists()
        )

        self.assertFalse(
            BookingSeat.objects.filter(
                booking=self.booking,
                seat=self.new_seat,
            ).exists()
        )

    @patch("movies.views.render")
    @patch("movies.views.create_razorpay_order_for_booking")
    def test_previous_unpaid_payment_is_cancelled(
        self,
        mock_create_order,
        mock_render,
    ):
        mock_create_order.side_effect = self.fake_create_razorpay_order
        mock_render.return_value = HttpResponse("Mock payment page")

        old_payment = self.create_payment(
            self.booking,
            "OLD_ORDER_002",
            status="PENDING",
        )

        response = self.client.post(
            self.change_seats_url(),
            {"seats": [str(self.new_seat.id)]},
        )

        self.assertEqual(response.status_code, 200)

        old_payment.refresh_from_db()

        self.assertEqual(
            old_payment.status,
            "CANCELLED",
        )

        self.assertTrue(
            BookingSeat.objects.filter(
                booking=self.booking,
                seat=self.new_seat,
            ).exists()
        )
