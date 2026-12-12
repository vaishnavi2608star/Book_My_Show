
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from decimal import Decimal
from datetime import timedelta
from unittest.mock import patch
from django.db import close_old_connections, connection
from unittest import skipIf

from django.test import TransactionTestCase, Client
from django.contrib.auth import get_user_model
from django.db import close_old_connections
from django.http import HttpResponse
from django.urls import reverse
from django.utils import timezone

from .models import Movie, Theater, Seat, BookingSeat


class SeatBookingConcurrencyTest(TransactionTestCase):

    def setUp(self):
        User = get_user_model()

        self.user1 = User.objects.create_user(
            username="testuser1",
            password="testpassword123"
        )

        self.user2 = User.objects.create_user(
            username="testuser2",
            password="testpassword123"
        )

        self.movie = Movie.objects.create(
            name="Concurrency Test Movie",
            image="movies/concurrency-test.jpg"
        )

        self.theater = Theater.objects.create(
            name="Concurrency Test Theater",
            movie=self.movie,
            time=timezone.now() + timedelta(days=1),
            city="Nashik",
            ticket_price=Decimal("200.00")
        )

        self.seat = Seat.objects.create(
            theater=self.theater,
            seat_number="A1"
        )

        self.barrier = Barrier(2)

        # Prepare login sessions sequentially.
        self.client1 = Client()
        self.client1.force_login(self.user1)

        self.client2 = Client()
        self.client2.force_login(self.user2)

    def make_booking_request(self, client):

        close_old_connections()

        try:
            # Both users start their requests together.
            self.barrier.wait(timeout=30)

            response = client.post(
                reverse(
                    "book_seats",
                    kwargs={"theater_id": self.theater.id}
                ),
                {"seats": [str(self.seat.id)]}
            )

            return (
                f"STATUS: {response.status_code} | "
                f"BODY: {response.content.decode(errors='replace')} | "
                f"REDIRECT: {response.get('Location', '')}"
            )

        except Exception as error:
            return (
                f"THREAD ERROR: {type(error).__name__}: {error}"
            )

        finally:
            close_old_connections()
    @skipIf(
        connection.vendor == "sqlite",
        "True concurrent row-locking test requires PostgreSQL."
    )

    @patch("movies.views.render")
    @patch("movies.views.create_razorpay_order_for_booking")
    def test_two_users_cannot_book_same_seat(
        self,
        mock_razorpay,
        mock_render
    ):

        mock_razorpay.return_value = (
            SimpleNamespace(
                amount=Decimal("200.00"),
                currency="INR"
            ),
            {"id": "order_test_only"}
        )

        mock_render.side_effect = (
            lambda request, template, context:
            HttpResponse(context.get("error", "SUCCESS"))
        )

        with ThreadPoolExecutor(max_workers=2) as executor:

            future1 = executor.submit(
                self.make_booking_request,
                self.client1
            )

            future2 = executor.submit(
                self.make_booking_request,
                self.client2
            )

            result1 = future1.result(timeout=40)
            result2 = future2.result(timeout=40)

        booking_count = BookingSeat.objects.filter(
            seat=self.seat
        ).count()

        print("\nUSER 1 RESPONSE:", result1)
        print("\nUSER 2 RESPONSE:", result2)
        print("\nBOOKING ASSOCIATIONS:", booking_count)

        # The same seat must never be assigned twice.
        self.assertEqual(
            booking_count,
            1,
            "Expected exactly one successful seat reservation."
        )

        # Only one Razorpay order should be created.
        self.assertEqual(
            mock_razorpay.call_count,
            1,
            "Razorpay order should be created only once."
        )

        # At least one request must succeed.
        self.assertTrue(
            "SUCCESS" in result1 or "SUCCESS" in result2,
            "At least one user should successfully reserve the seat."
        )
