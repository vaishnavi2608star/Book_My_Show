from decimal import Decimal
import hashlib
import hmac
import json
import uuid
from datetime import timedelta

from django.core.paginator import Paginator
from django.db import transaction, IntegrityError
from django.db.models import (
    Avg,
    Count,
    Q,
    Case,
    When,
    Value,
    IntegerField,
    Min,
)
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.conf import settings

from .models import (
    Movie,
    Genre,
    Language,
    Theater,
    Seat,
    Booking,
    BookingSeat,
    Payment,
    Review,
    ReviewReport,
    RecentlyViewedMovie,
)

from .tasks import generate_ticket_and_send_email
from .razorpay_client import client


# =========================================================
# MOVIE LIST
# =========================================================

def movie_list(request):

    # =================================================
    # GET FILTER VALUES
    # =================================================

    search = request.GET.get("search", "").strip()
    selected_genre = request.GET.get("genre", "").strip()
    selected_language = request.GET.get("language", "").strip()
    selected_city = request.GET.get("city", "").strip()
    selected_theater = request.GET.get("theater", "").strip()
    selected_release_date = request.GET.get("release_date", "").strip()
    selected_min_rating = request.GET.get("min_rating", "").strip()
    selected_show_timing = request.GET.get("show_timing", "").strip()
    selected_sort = request.GET.get("sort", "popularity").strip()

    # =================================================
    # BASE QUERY
    # =================================================

    movie_queryset = (
        Movie.objects
        .all()
        .prefetch_related(
            "genre",
            "language",
            "cast",
        )
    )

    # =================================================
    # SEARCH
    # =================================================

    if search:
        movie_queryset = movie_queryset.filter(
            Q(name__icontains=search)
            | Q(description__icontains=search)
            | Q(cast__name__icontains=search)
        )

    # =================================================
    # GENRE
    # =================================================

    if selected_genre:
        movie_queryset = movie_queryset.filter(
            genre__name=selected_genre
        )

    # =================================================
    # LANGUAGE
    # =================================================

    if selected_language:
        movie_queryset = movie_queryset.filter(
            language__name=selected_language
        )

    # =================================================
    # CITY
    # =================================================

    if selected_city:
        movie_queryset = movie_queryset.filter(
            theaters__city=selected_city
        )

    # =================================================
    # THEATER
    # =================================================

    if selected_theater:
        movie_queryset = movie_queryset.filter(
            theaters__name=selected_theater
        )

    # =================================================
    # RELEASE DATE
    # =================================================

    if selected_release_date:
        movie_queryset = movie_queryset.filter(
            release_date=selected_release_date
        )

    # =================================================
    # MINIMUM RATING
    # =================================================

    if selected_min_rating:
        try:
            min_rating = float(selected_min_rating)

            movie_queryset = movie_queryset.filter(
                rating__gte=min_rating
            )

        except ValueError:
            pass

    # =================================================
    # SHOW TIMING
    # =================================================

    if selected_show_timing:

        if selected_show_timing == "morning":

            movie_queryset = movie_queryset.filter(
                theaters__time__hour__gte=6,
                theaters__time__hour__lt=12,
            )

        elif selected_show_timing == "afternoon":

            movie_queryset = movie_queryset.filter(
                theaters__time__hour__gte=12,
                theaters__time__hour__lt=17,
            )

        elif selected_show_timing == "evening":

            movie_queryset = movie_queryset.filter(
                theaters__time__hour__gte=17,
                theaters__time__hour__lt=21,
            )

        elif selected_show_timing == "night":

            movie_queryset = movie_queryset.filter(
                theaters__time__hour__gte=21,
                theaters__time__hour__lt=24,
            )

    # =================================================
    # REMOVE DUPLICATES
    # =================================================

    movie_queryset = movie_queryset.distinct()

    # =================================================
    # SORTING
    # =================================================

    if selected_sort == "newest":

        movie_queryset = movie_queryset.order_by(
            "-release_date",
            "-id",
        )

    elif selected_sort == "rating":

        movie_queryset = movie_queryset.order_by(
            "-rating",
            "-popularity",
        )

    elif selected_sort == "price":

        movie_queryset = movie_queryset.annotate(
            lowest_ticket_price=Min(
                "theaters__ticket_price"
            )
        ).order_by(
            "lowest_ticket_price",
            "-rating",
        )

    else:

        movie_queryset = movie_queryset.order_by(
            "-popularity",
            "-rating",
            "-id",
        )

    # =================================================
    # TOTAL RESULT COUNT
    # =================================================

    result_count = movie_queryset.count()

    # =================================================
    # PAGINATION
    # =================================================

    paginator = Paginator(
        movie_queryset,
        8
    )

    page_number = request.GET.get("page")

    movies = paginator.get_page(
        page_number
    )

    # =================================================
    # FILTER OPTIONS
    # =================================================

    genres = Genre.objects.values_list(
        "name",
        flat=True
    ).order_by("name")

    languages = Language.objects.values_list(
        "name",
        flat=True
    ).order_by("name")

    cities = Theater.objects.values_list(
        "city",
        flat=True
    ).distinct().order_by("city")

    theaters = Theater.objects.values_list(
        "name",
        flat=True
    ).distinct().order_by("name")

    # =================================================
    # RECOMMENDATIONS
    # =================================================

    recommended_movies = Movie.objects.none()

    if request.user.is_authenticated:

        # ---------------------------------------------
        # Movies from booking history
        # ---------------------------------------------

        booked_movie_ids = list(
            Booking.objects.filter(
                user=request.user
            ).values_list(
                "movie_id",
                flat=True
            )
        )

        # ---------------------------------------------
        # Recently viewed movies
        # ---------------------------------------------

        recently_viewed_ids = list(
            RecentlyViewedMovie.objects.filter(
                user=request.user
            )
            .order_by("-viewed_at")
            .values_list(
                "movie_id",
                flat=True
            )[:10]
        )

        preference_movie_ids = (
            booked_movie_ids
            + recently_viewed_ids
        )

        if preference_movie_ids:

            preferred_genres = Genre.objects.filter(
                movies__id__in=preference_movie_ids
            ).distinct()

            preferred_languages = Language.objects.filter(
                movies__id__in=preference_movie_ids
            ).distinct()

            recommended_movies = (
                Movie.objects
                .filter(
                    Q(genre__in=preferred_genres)
                    | Q(language__in=preferred_languages)
                )
                .exclude(
                    id__in=preference_movie_ids
                )
                .annotate(
                    matching_genres=Count(
                        "genre",
                        filter=Q(
                            genre__in=preferred_genres
                        ),
                        distinct=True,
                    ),
                    matching_languages=Count(
                        "language",
                        filter=Q(
                            language__in=preferred_languages
                        ),
                        distinct=True,
                    ),
                )
                .order_by(
                    "-matching_genres",
                    "-matching_languages",
                    "-popularity",
                    "-rating",
                )
                .prefetch_related(
                    "genre",
                    "language",
                    "cast",
                )
                .distinct()[:6]
            )

        # ---------------------------------------------
        # Fallback recommendation
        # ---------------------------------------------

        if not recommended_movies.exists():

            recommended_movies = (
                Movie.objects
                .order_by(
                    "-popularity",
                    "-rating",
                )
                .prefetch_related(
                    "genre",
                    "language",
                    "cast",
                )[:6]
            )

    else:

        recommended_movies = (
            Movie.objects
            .order_by(
                "-popularity",
                "-rating",
            )
            .prefetch_related(
                "genre",
                "language",
                "cast",
            )[:6]
        )

    # =================================================
    # CONTEXT
    # =================================================

    return render(
        request,
        "movies/movie_list.html",
        {
            "movies": movies,
            "result_count": result_count,
            "genres": genres,
            "languages": languages,
            "cities": cities,
            "theaters": theaters,
            "search": search,
            "selected_genre": selected_genre,
            "selected_language": selected_language,
            "selected_city": selected_city,
            "selected_theater": selected_theater,
            "selected_release_date": selected_release_date,
            "selected_min_rating": selected_min_rating,
            "selected_show_timing": selected_show_timing,
            "selected_sort": selected_sort,
            "recommended_movies": recommended_movies,
        },
    )


# =========================================================
# MOVIE DETAIL
# =========================================================

def movie_detail(request, movie_id):

    movie = get_object_or_404(
        Movie.objects.prefetch_related(
            "genre",
            "language",
            "cast",
            "posters",
            "reviews__user",
        ),
        id=movie_id,
    )

    if request.user.is_authenticated:

        RecentlyViewedMovie.objects.update_or_create(
            user=request.user,
            movie=movie,
            defaults={
                "viewed_at": timezone.now()
            },
        )

    # =================================================
    # REVIEWS
    # =================================================

    reviews = (
        movie.reviews
        .filter(is_approved=True)
        .select_related("user")
        .order_by("-created_at")
    )

    user_review = None
    can_review = False

    if request.user.is_authenticated:

        user_review = Review.objects.filter(
            user=request.user,
            movie=movie,
        ).first()

        can_review = Booking.objects.filter(
            user=request.user,
            movie=movie,
            watched=True,
        ).exists()

    # =================================================
    # SIMILAR MOVIES
    # =================================================

    similar_movies = (
        Movie.objects
        .filter(
            Q(genre__in=movie.genre.all())
            | Q(language__in=movie.language.all())
        )
        .exclude(id=movie.id)
        .annotate(
            same_genre=Count(
                "genre",
                filter=Q(
                    genre__in=movie.genre.all()
                ),
                distinct=True,
            ),
            same_language=Count(
                "language",
                filter=Q(
                    language__in=movie.language.all()
                ),
                distinct=True,
            ),
        )
        .annotate(
            similarity_score=Case(

                When(
                    same_genre__gt=0,
                    same_language__gt=0,
                    then=Value(3),
                ),

                When(
                    same_genre__gt=0,
                    then=Value(2),
                ),

                When(
                    same_language__gt=0,
                    then=Value(1),
                ),

                default=Value(0),

                output_field=IntegerField(),
            ),

            similarity_reason=Case(

                When(
                    same_genre__gt=0,
                    same_language__gt=0,
                    then=Value(
                        "Same Genre + Same Language"
                    ),
                ),

                When(
                    same_genre__gt=0,
                    then=Value("Same Genre"),
                ),

                When(
                    same_language__gt=0,
                    then=Value("Same Language"),
                ),

                default=Value(
                    "Recommended for You"
                ),
            ),
        )
        .distinct()
        .order_by(
            "-similarity_score",
            "-popularity",
        )[:6]
    )

    # =================================================
    # TRENDING MOVIES
    # =================================================

    trending_movies = (
        Movie.objects
        .exclude(id=movie.id)
        .order_by("-popularity")[:6]
    )

    # =================================================
    # RECENTLY RELEASED
    # =================================================

    recently_released = (
        Movie.objects
        .exclude(id=movie.id)
        .exclude(release_date=None)
        .order_by("-release_date")[:6]
    )

    # =================================================
    # RETURN
    # =================================================

    return render(
        request,
        "movies/movie_detail.html",
        {
            "movie": movie,
            "reviews": reviews,
            "user_review": user_review,
            "can_review": can_review,
            "similar_movies": similar_movies,
            "trending_movies": trending_movies,
            "recently_released": recently_released,
        },
    )


# =========================================================
# RELEASE EXPIRED BOOKINGS
# =========================================================

def release_expired_bookings():

    now = timezone.now()

    expired_bookings = (
        Booking.objects
        .filter(
            status="PENDING",
            reserved_until__isnull=False,
            reserved_until__lte=now,
        )
        .prefetch_related(
            "booking_seats__seat"
        )
    )

    for booking in expired_bookings:

        with transaction.atomic():

            locked_booking = (
                Booking.objects
                .select_for_update()
                .filter(
                    id=booking.id,
                    status="PENDING",
                )
                .first()
            )

            if not locked_booking:
                continue

            if (
                locked_booking.reserved_until
                and locked_booking.reserved_until > now
            ):
                continue

            booking_seats = list(
                BookingSeat.objects
                .select_related("seat")
                .filter(
                    booking=locked_booking
                )
            )

            for booking_seat in booking_seats:

                seat = booking_seat.seat

                seat.is_booked = False

                seat.save(
                    update_fields=["is_booked"]
                )

            BookingSeat.objects.filter(
                booking=locked_booking
            ).delete()

            locked_booking.status = "EXPIRED"

            locked_booking.save(
                update_fields=["status"]
            )


# =========================================================
# THEATER LIST
# =========================================================

def theater_list(request, movie_id):

    release_expired_bookings()

    movie = get_object_or_404(
        Movie,
        id=movie_id,
    )

    theaters = (
        Theater.objects
        .filter(movie=movie)
        .annotate(
            available_seat_count=Count(
                "seats",
                filter=Q(
                    seats__is_booked=False
                ),
            )
        )
        .order_by("time")
    )

    return render(
        request,
        "movies/theater_list.html",
        {
            "movie": movie,
            "theaters": theaters,
        },
    )


# =========================================================
# RAZORPAY ORDER CREATION
# =========================================================

def create_razorpay_order_for_booking(booking):

    booking_seats_count = (
        booking.booking_seats.count()
    )

    if booking_seats_count <= 0:
        raise ValueError(
            "No seats are associated with this booking."
        )

    total_amount = (
        booking.theater.ticket_price
        * booking_seats_count
    )

    total_amount = Decimal(total_amount)

    amount_in_paise = int(
        total_amount * Decimal("100")
    )

    order_data = {
        "amount": amount_in_paise,
        "currency": "INR",
        "receipt": booking.booking_reference,
        "notes": {
            "booking_reference":
                booking.booking_reference,

            "booking_id":
                str(booking.id),
        },
    }

    razorpay_order = client.order.create(
        data=order_data
    )

    payment = Payment.objects.create(
        booking=booking,
        razorpay_order_id=razorpay_order["id"],
        amount=total_amount,
        currency="INR",
        status="CREATED",
    )

    return payment, razorpay_order


# =========================================================
# BOOK SEATS
# =========================================================

@login_required
def book_seats(request, theater_id):

    # Remove old expired reservations first.
    release_expired_bookings()

    theater = get_object_or_404(
        Theater.objects.select_related("movie"),
        id=theater_id,
    )

    seats = (
        Seat.objects
        .filter(theater=theater)
        .order_by("seat_number")
    )

    # =================================================
    # SEAT CONTEXT
    # =================================================

    def get_seat_context():

        active_pending_booking_ids = (
            Booking.objects
            .filter(
                user=request.user,
                theater=theater,
                status="PENDING",
                reserved_until__gt=timezone.now(),
            )
            .values_list(
                "id",
                flat=True,
            )
        )

        pending_seat_ids = (
            BookingSeat.objects
            .filter(
                booking_id__in=active_pending_booking_ids
            )
            .values_list(
                "seat_id",
                flat=True,
            )
        )

        confirmed_booking_ids = (
            Booking.objects
            .filter(
                theater=theater,
                status="CONFIRMED",
            )
            .values_list(
                "id",
                flat=True,
            )
        )

        confirmed_seat_ids = (
            BookingSeat.objects
            .filter(
                booking_id__in=confirmed_booking_ids
            )
            .values_list(
                "seat_id",
                flat=True,
            )
        )

        return (
            pending_seat_ids,
            confirmed_seat_ids,
        )

    # =================================================
    # POST
    # =================================================

    if request.method == "POST":

        selected_seat_ids = request.POST.getlist(
            "seats"
        )

        # ---------------------------------------------
        # NO SEAT SELECTED
        # ---------------------------------------------

        if not selected_seat_ids:

            pending_ids, confirmed_ids = (
                get_seat_context()
            )

            return render(
                request,
                "movies/seat-selection.html",
                {
                    "theater": theater,
                    "seats": seats,
                    "pending_seat_ids": pending_ids,
                    "confirmed_seat_ids": confirmed_ids,
                    "error":
                        "Please select at least one seat.",
                },
            )

        try:

            # =================================================
            # ATOMIC TRANSACTION
            # =================================================

            with transaction.atomic():

                selected_seats = list(
                    Seat.objects
                    .select_for_update()
                    .filter(
                        id__in=selected_seat_ids,
                        theater=theater,
                    )
                )

                # ---------------------------------------------
                # INVALID SEAT IDS
                # ---------------------------------------------

                if (
                    len(selected_seats)
                    != len(set(selected_seat_ids))
                ):
                    raise ValueError(
                        "One or more selected seats are invalid."
                    )

                # ---------------------------------------------
                # CHECK EXISTING BOOKING SEATS
                # ---------------------------------------------

                now = timezone.now()

                for seat in selected_seats:

                    existing_booking_seats = (
                        BookingSeat.objects
                        .select_related("booking")
                        .filter(seat=seat)
                    )

                    for booking_seat in (
                        existing_booking_seats
                    ):

                        existing_booking = (
                            booking_seat.booking
                        )

                        if (
                            existing_booking.status
                            == "CONFIRMED"
                        ):
                            raise ValueError(
                                f"Seat "
                                f"{seat.seat_number} "
                                f"is already booked."
                            )

                        if (
                            existing_booking.status
                            == "PENDING"
                        ):

                            if (
                                existing_booking
                                .reserved_until
                                and
                                existing_booking.reserved_until
                                > now
                            ):
                                raise ValueError(
                                    f"Seat "
                                    f"{seat.seat_number} "
                                    f"is temporarily reserved."
                                )

                            # Old pending booking expired.
                            seat.is_booked = False
                            seat.save(
                                update_fields=[
                                    "is_booked"
                                ]
                            )

                            booking_seat.delete()

                            if not BookingSeat.objects.filter(
                                booking=existing_booking
                            ).exists():

                                existing_booking.status = (
                                    "EXPIRED"
                                )

                                existing_booking.save(
                                    update_fields=[
                                        "status"
                                    ]
                                )

                        elif existing_booking.status in [
                            "FAILED",
                            "CANCELLED",
                            "EXPIRED",
                        ]:

                            booking_seat.delete()

                            seat.is_booked = False

                            seat.save(
                                update_fields=[
                                    "is_booked"
                                ]
                            )

                # ---------------------------------------------
                # FINAL SEAT CHECK
                # ---------------------------------------------

                booked_seats = [
                    seat
                    for seat in selected_seats
                    if seat.is_booked
                ]

                if booked_seats:

                    booked_numbers = ", ".join(
                        seat.seat_number
                        for seat in booked_seats
                    )

                    raise ValueError(
                        "These seats are already booked: "
                        + booked_numbers
                    )

                # ---------------------------------------------
                # CREATE BOOKING
                # ---------------------------------------------

                booking_reference = (
                    "BMS"
                    + uuid.uuid4()
                    .hex[:12]
                    .upper()
                )

                booking = Booking.objects.create(
                    user=request.user,
                    movie=theater.movie,
                    theater=theater,
                    booking_reference=booking_reference,
                    payment_reference="",
                    status="PENDING",
                    reserved_until=(
                        timezone.now()
                        + timedelta(minutes=10)
                    ),
                )

                # ---------------------------------------------
                # CREATE BOOKING SEATS
                # ---------------------------------------------

                for seat in selected_seats:

                    BookingSeat.objects.create(
                        booking=booking,
                        seat=seat,
                    )

                    seat.is_booked = True

                    seat.save(
                        update_fields=[
                            "is_booked"
                        ]
                    )

                # ---------------------------------------------
                # CREATE RAZORPAY ORDER
                # ---------------------------------------------

                payment, razorpay_order = (
                    create_razorpay_order_for_booking(
                        booking
                    )
                )

            # =================================================
            # SHOW PAYMENT PAGE
            # =================================================

            return render(
                request,
                "movies/payment.html",
                {
                    "booking": booking,
                    "payment": payment,
                    "razorpay_order_id":
                        razorpay_order["id"],
                    "razorpay_key_id":
                        settings.RAZORPAY_KEY_ID,
                    "amount_in_paise":
                        int(
                            payment.amount
                            * Decimal("100")
                        ),
                    "amount":
                        payment.amount,
                    "currency":
                        payment.currency,
                    "reserved_until":
                        booking.reserved_until,
                },
            )

        # =================================================
        # VALUE ERROR
        # =================================================

        except ValueError as error:

            pending_ids, confirmed_ids = (
                get_seat_context()
            )

            return render(
                request,
                "movies/seat-selection.html",
                {
                    "theater": theater,
                    "seats": seats,
                    "pending_seat_ids": pending_ids,
                    "confirmed_seat_ids": confirmed_ids,
                    "error": str(error),
                },
            )

        # =================================================
        # DATABASE ERROR
        # =================================================

        except IntegrityError as error:

            print(
                "BOOKING INTEGRITY ERROR:",
                error,
            )

            pending_ids, confirmed_ids = (
                get_seat_context()
            )

            return render(
                request,
                "movies/seat-selection.html",
                {
                    "theater": theater,
                    "seats": seats,
                    "pending_seat_ids": pending_ids,
                    "confirmed_seat_ids": confirmed_ids,
                    "error":
                        "Booking failed because "
                        "the selected seat is already booked.",
                },
            )

        # =================================================
        # UNEXPECTED ERROR
        # =================================================

        except Exception as error:

            print(
                "BOOKING UNEXPECTED ERROR:",
                repr(error),
            )

            pending_ids, confirmed_ids = (
                get_seat_context()
            )

            return render(
                request,
                "movies/seat-selection.html",
                {
                    "theater": theater,
                    "seats": seats,
                    "pending_seat_ids": pending_ids,
                    "confirmed_seat_ids": confirmed_ids,
                    "error":
                        "Booking failed: "
                        + str(error),
                },
            )

    # =================================================
    # GET
    # =================================================

    pending_ids, confirmed_ids = (
        get_seat_context()
    )

    return render(
        request,
        "movies/seat-selection.html",
        {
            "theater": theater,
            "seats": seats,
            "pending_seat_ids": pending_ids,
            "confirmed_seat_ids": confirmed_ids,
        },
    )


# =========================================================
# MARK PAYMENT FAILED
# =========================================================

def mark_payment_failed(
    payment,
    failure_reason="Payment failed.",
):

    now = timezone.now()

    with transaction.atomic():

        locked_payment = (
            Payment.objects
            .select_for_update()
            .select_related("booking")
            .get(id=payment.id)
        )

        locked_booking = (
            Booking.objects
            .select_for_update()
            .get(
                id=locked_payment.booking_id
            )
        )

        # -------------------------------------------------
        # NEVER DOWNGRADE A SUCCESSFUL PAYMENT
        # -------------------------------------------------

        if (
            locked_payment.status
            == "CAPTURED"
        ):
            return locked_booking

        if (
            locked_booking.status
            == "CONFIRMED"
        ):
            return locked_booking

        # -------------------------------------------------
        # MARK ONLY THIS PAYMENT ATTEMPT FAILED
        # -------------------------------------------------

        locked_payment.status = "FAILED"

        locked_payment.failure_reason = (
            failure_reason
        )

        locked_payment.save(
            update_fields=[
                "status",
                "failure_reason",
                "updated_at",
            ]
        )

        # -------------------------------------------------
        # IF RESERVATION HAS EXPIRED,
        # RELEASE SEATS
        # -------------------------------------------------

        if (
            locked_booking.status
            == "PENDING"
            and
            locked_booking.reserved_until
            and
            locked_booking.reserved_until
            <= now
        ):

            booking_seats = list(
                BookingSeat.objects
                .select_related("seat")
                .filter(
                    booking=locked_booking
                )
            )

            for booking_seat in booking_seats:

                seat = booking_seat.seat

                seat.is_booked = False

                seat.save(
                    update_fields=[
                        "is_booked"
                    ]
                )

            BookingSeat.objects.filter(
                booking=locked_booking
            ).delete()

            locked_booking.status = "EXPIRED"

            locked_booking.save(
                update_fields=[
                    "status"
                ]
            )

        return locked_booking


# =========================================================
# VERIFY RAZORPAY PAYMENT
# =========================================================

@login_required
def verify_payment(request):

    if request.method != "POST":

        return redirect(
            "booking_history"
        )

    razorpay_payment_id = (
        request.POST.get(
            "razorpay_payment_id"
        )
    )

    razorpay_order_id = (
        request.POST.get(
            "razorpay_order_id"
        )
    )

    razorpay_signature = (
        request.POST.get(
            "razorpay_signature"
        )
    )

    # =================================================
    # CHECK PAYMENT DATA
    # =================================================

    if not all(
        [
            razorpay_payment_id,
            razorpay_order_id,
            razorpay_signature,
        ]
    ):

        messages.error(
            request,
            "Payment verification information is incomplete.",
        )

        return redirect(
            "booking_history"
        )

    try:

        # =================================================
        # GET PAYMENT
        # =================================================

        payment = get_object_or_404(
            Payment.objects.select_related(
                "booking",
                "booking__user",
                "booking__movie",
                "booking__theater",
            ),
            razorpay_order_id=razorpay_order_id,
        )

        booking = payment.booking

        # =================================================
        # OWNERSHIP CHECK
        # =================================================

        if booking.user_id != request.user.id:

            raise PermissionError(
                "You are not allowed to verify this payment."
            )

        # =================================================
        # IDEMPOTENCY CHECK
        # =================================================

        if (
            payment.status == "CAPTURED"
            and booking.status == "CONFIRMED"
        ):

            return redirect(
                "booking_confirmation",
                booking_id=booking.id,
            )

        # =================================================
        # VERIFY RAZORPAY SIGNATURE
        # =================================================

        signature_data = {
            "razorpay_order_id":
                razorpay_order_id,

            "razorpay_payment_id":
                razorpay_payment_id,

            "razorpay_signature":
                razorpay_signature,
        }

        client.utility.verify_payment_signature(
            signature_data
        )

        # =================================================
        # FETCH PAYMENT FROM RAZORPAY
        # =================================================

        razorpay_payment = (
            client.payment.fetch(
                razorpay_payment_id
            )
        )

        # =================================================
        # VERIFY ORDER ID
        # =================================================

        fetched_order_id = (
            razorpay_payment.get(
                "order_id"
            )
        )

        if (
            fetched_order_id
            != payment.razorpay_order_id
        ):

            raise ValueError(
                "Payment does not belong to this order."
            )

        # =================================================
        # VERIFY AMOUNT
        # =================================================

        razorpay_amount = (
            razorpay_payment.get(
                "amount"
            )
        )

        expected_amount = int(
            payment.amount
            * Decimal("100")
        )

        if (
            razorpay_amount is None
            or
            int(razorpay_amount)
            != expected_amount
        ):

            raise ValueError(
                "Payment amount does not match booking amount."
            )

        # =================================================
        # VERIFY PAYMENT STATUS
        # =================================================

        razorpay_status = (
            razorpay_payment.get(
                "status"
            )
        )

        if razorpay_status != "captured":

            mark_payment_failed(
                payment,
                (
                    "Razorpay payment status: "
                    + str(razorpay_status)
                ),
            )

            messages.error(
                request,
                "Payment was not captured. "
                "You can retry while your seats are reserved.",
            )

            return redirect(
                "booking_confirmation",
                booking_id=booking.id,
            )

        # =================================================
        # CONFIRM BOOKING ATOMICALLY
        # =================================================

        with transaction.atomic():

            locked_booking = (
                Booking.objects
                .select_for_update()
                .get(id=booking.id)
            )

            locked_payment = (
                Payment.objects
                .select_for_update()
                .get(id=payment.id)
            )

            # ---------------------------------------------
            # DUPLICATE CONFIRMATION
            # ---------------------------------------------

            if (
                locked_payment.status
                == "CAPTURED"
                and
                locked_booking.status
                == "CONFIRMED"
            ):

                return redirect(
                    "booking_confirmation",
                    booking_id=locked_booking.id,
                )

            # ---------------------------------------------
            # CHECK BOOKING STATUS
            # ---------------------------------------------

            if (
                locked_booking.status
                != "PENDING"
            ):

                if (
                    locked_booking.status
                    == "CONFIRMED"
                ):

                    return redirect(
                        "booking_confirmation",
                        booking_id=locked_booking.id,
                    )

                messages.error(
                    request,
                    "This booking is no longer available.",
                )

                return redirect(
                    "booking_history"
                )

            # ---------------------------------------------
            # CHECK RESERVATION EXPIRY
            # ---------------------------------------------

            if (
                locked_booking.reserved_until
                and
                locked_booking.reserved_until
                <= timezone.now()
            ):

                booking_seats = list(
                    BookingSeat.objects
                    .select_related("seat")
                    .filter(
                        booking=locked_booking
                    )
                )

                for booking_seat in booking_seats:

                    seat = booking_seat.seat

                    seat.is_booked = False

                    seat.save(
                        update_fields=[
                            "is_booked"
                        ]
                    )

                BookingSeat.objects.filter(
                    booking=locked_booking
                ).delete()

                locked_booking.status = "EXPIRED"

                locked_booking.save(
                    update_fields=[
                        "status"
                    ]
                )

                raise ValueError(
                    "The seat reservation expired."
                )

            # ---------------------------------------------
            # UPDATE PAYMENT
            # ---------------------------------------------

            locked_payment.razorpay_payment_id = (
                razorpay_payment_id
            )

            locked_payment.razorpay_signature = (
                razorpay_signature
            )

            locked_payment.status = "CAPTURED"

            locked_payment.payment_method = (
                razorpay_payment.get(
                    "method"
                )
            )

            locked_payment.save(
                update_fields=[
                    "razorpay_payment_id",
                    "razorpay_signature",
                    "status",
                    "payment_method",
                    "updated_at",
                ]
            )

            # ---------------------------------------------
            # CONFIRM BOOKING
            # ---------------------------------------------

            locked_booking.status = "CONFIRMED"

            locked_booking.payment_reference = (
                razorpay_payment_id
            )

            locked_booking.save(
                update_fields=[
                    "status",
                    "payment_reference",
                ]
            )

            booking_id = locked_booking.id

        # =================================================
        # GENERATE TICKET AFTER DATABASE COMMIT
        # =================================================

        transaction.on_commit(
            lambda booking_id=booking_id:
            generate_ticket_and_send_email.delay(
                booking_id
            )
        )

        messages.success(
            request,
            "Payment successful! Your booking is confirmed.",
        )

        return redirect(
            "booking_confirmation",
            booking_id=booking_id,
        )

    # =================================================
    # PERMISSION ERROR
    # =================================================

    except PermissionError:

        messages.error(
            request,
            "You are not allowed to verify this payment.",
        )

        return redirect(
            "booking_history"
        )

    # =================================================
    # OTHER ERRORS
    # =================================================

    except Exception as error:

        print(
            "PAYMENT VERIFICATION ERROR:",
            repr(error),
        )

        messages.error(
            request,
            "Payment verification failed. "
            "Please check your payment status.",
        )

        return redirect(
            "booking_history"
        )


# =========================================================
# RELEASE BOOKING SEATS
# =========================================================

def release_booking_seats(
    booking,
    status="CANCELLED",
):

    with transaction.atomic():

        locked_booking = (
            Booking.objects
            .select_for_update()
            .filter(
                id=booking.id
            )
            .first()
        )

        if not locked_booking:
            return

        # Never release seats from a confirmed booking.
        if locked_booking.status == "CONFIRMED":
            return

        booking_seats = list(
            BookingSeat.objects
            .select_related("seat")
            .filter(
                booking=locked_booking
            )
        )

        for booking_seat in booking_seats:

            seat = booking_seat.seat

            seat.is_booked = False

            seat.save(
                update_fields=[
                    "is_booked"
                ]
            )

        BookingSeat.objects.filter(
            booking=locked_booking
        ).delete()

        locked_booking.status = status

        locked_booking.save(
            update_fields=[
                "status"
            ]
        )


# =========================================================
# CANCEL PAYMENT
# =========================================================

@login_required
def cancel_payment(request, booking_id):

    booking = get_object_or_404(
        Booking,
        id=booking_id,
        user=request.user,
    )

    # -------------------------------------------------
    # CONFIRMED BOOKING
    # -------------------------------------------------

    if booking.status == "CONFIRMED":

        messages.info(
            request,
            "This booking is already confirmed.",
        )

        return redirect(
            "booking_confirmation",
            booking_id=booking.id,
        )

    # -------------------------------------------------
    # CANCEL MUST BE POST
    # -------------------------------------------------

    if request.method != "POST":

        return redirect(
            "booking_history"
        )

    # -------------------------------------------------
    # GET LATEST PAYMENT
    # -------------------------------------------------

    payment = (
        Payment.objects
        .filter(
            booking=booking
        )
        .order_by("-created_at")
        .first()
    )

    # -------------------------------------------------
    # CANCEL PAYMENT ATTEMPT
    # -------------------------------------------------

    if payment:

        with transaction.atomic():

            locked_payment = (
                Payment.objects
                .select_for_update()
                .get(
                    id=payment.id
                )
            )

            if (
                locked_payment.status
                not in [
                    "CAPTURED",
                    "REFUNDED",
                ]
            ):

                locked_payment.status = (
                    "CANCELLED"
                )

                locked_payment.failure_reason = (
                    "Payment cancelled by user."
                )

                locked_payment.save(
                    update_fields=[
                        "status",
                        "failure_reason",
                        "updated_at",
                    ]
                )

    # -------------------------------------------------
    # RELEASE SEATS
    # -------------------------------------------------

    release_booking_seats(
        booking,
        status="CANCELLED",
    )

    messages.success(
        request,
        "Payment cancelled and your selected seats have been released.",
    )

    return redirect(
        "booking_history"
    )


# =========================================================
# RETRY PAYMENT
# =========================================================

@login_required
def retry_payment(request, booking_id):

    release_expired_bookings()

    booking = get_object_or_404(
        Booking.objects.select_related(
            "movie",
            "theater",
            "user",
        ),
        id=booking_id,
        user=request.user,
    )

    # -------------------------------------------------
    # ALREADY CONFIRMED
    # -------------------------------------------------

    if booking.status == "CONFIRMED":

        messages.info(
            request,
            "This booking is already confirmed.",
        )

        return redirect(
            "booking_confirmation",
            booking_id=booking.id,
        )

    # -------------------------------------------------
    # ONLY PENDING BOOKINGS CAN RETRY
    # -------------------------------------------------

    if booking.status != "PENDING":

        messages.error(
            request,
            "This booking is no longer available for payment.",
        )

        return redirect(
            "booking_history"
        )

    # -------------------------------------------------
    # RESERVATION EXPIRED
    # -------------------------------------------------

    if (
        booking.reserved_until
        and
        booking.reserved_until
        <= timezone.now()
    ):

        release_booking_seats(
            booking,
            status="EXPIRED",
        )

        messages.error(
            request,
            "Your seat reservation expired. "
            "Please select the seats again.",
        )

        return redirect(
            "theater_list",
            movie_id=booking.movie.id,
        )

    # -------------------------------------------------
    # CHECK BOOKING SEATS
    # -------------------------------------------------

    if not booking.booking_seats.exists():

        messages.error(
            request,
            "Your seat reservation is no longer available. "
            "Please select the seats again.",
        )

        return redirect(
            "theater_list",
            movie_id=booking.movie.id,
        )

    try:

        # -------------------------------------------------
        # CREATE NEW RAZORPAY ORDER
        # -------------------------------------------------

        with transaction.atomic():

            payment, razorpay_order = (
                create_razorpay_order_for_booking(
                    booking
                )
            )

        # -------------------------------------------------
        # RENDER PAYMENT PAGE
        # -------------------------------------------------

        return render(
            request,
            "movies/payment.html",
            {
                "booking": booking,
                "payment": payment,
                "razorpay_order_id":
                    razorpay_order["id"],
                "razorpay_key_id":
                    settings.RAZORPAY_KEY_ID,
                "amount_in_paise":
                    int(
                        payment.amount
                        * Decimal("100")
                    ),
                "amount":
                    payment.amount,
                "currency":
                    payment.currency,
                "reserved_until":
                    booking.reserved_until,
            },
        )

    except Exception as error:

        print(
            "RETRY PAYMENT ERROR:",
            repr(error),
        )

        messages.error(
            request,
            "Unable to restart payment. "
            "Please try again.",
        )

        return redirect(
            "booking_history"
        )


# =========================================================
# BOOKING CONFIRMATION
# =========================================================

@login_required
def booking_confirmation(
    request,
    booking_id,
):

    booking = get_object_or_404(
        Booking.objects
        .select_related(
            "movie",
            "theater",
        )
        .prefetch_related(
            "booking_seats__seat",
            "payments",
        ),
        id=booking_id,
        user=request.user,
    )

    seat_numbers = [
        booking_seat.seat.seat_number
        for booking_seat
        in booking.booking_seats.all()
    ]

    total_price = (
        len(seat_numbers)
        * booking.theater.ticket_price
    )

    latest_payment = (
        booking.payments
        .order_by("-created_at")
        .first()
    )

    return render(
        request,
        "movies/booking_confirmation.html",
        {
            "booking": booking,
            "seat_numbers": seat_numbers,
            "total_price": total_price,
            "payment": latest_payment,
        },
    )


# =========================================================
# BOOKING HISTORY
# =========================================================

@login_required
def booking_history(request):

    release_expired_bookings()

    bookings = (
        Booking.objects
        .filter(
            user=request.user
        )
        .select_related(
            "movie",
            "theater",
        )
        .prefetch_related(
            "booking_seats__seat",
            "payments",
        )
        .order_by(
            "-booked_at"
        )
    )

    booking_data = []

    for booking in bookings:

        seat_numbers = [
            booking_seat.seat.seat_number
            for booking_seat
            in booking.booking_seats.all()
        ]

        total_price = (
            len(seat_numbers)
            * booking.theater.ticket_price
        )

        latest_payment = (
            booking.payments
            .order_by("-created_at")
            .first()
        )

        booking_data.append(
            {
                "booking": booking,
                "seat_numbers": seat_numbers,
                "total_price": total_price,
                "payment": latest_payment,
            }
        )

    return render(
        request,
        "movies/booking_history.html",
        {
            "booking_data": booking_data,
        },
    )


# =========================================================
# RAZORPAY WEBHOOK
# =========================================================

# =========================================================
# RAZORPAY WEBHOOK
# =========================================================

@csrf_exempt
def razorpay_webhook(request):

    if request.method != "POST":

        return JsonResponse(
            {
                "error": "Only POST requests are allowed."
            },
            status=405,
        )

    webhook_secret = getattr(
        settings,
        "RAZORPAY_WEBHOOK_SECRET",
        None,
    )

    if not webhook_secret:

        return JsonResponse(
            {
                "error": "Webhook secret is not configured."
            },
            status=500,
        )

    # =====================================================
    # GET RAW BODY
    # =====================================================

    raw_body = request.body

    received_signature = request.headers.get(
        "X-Razorpay-Signature"
    )

    if not received_signature:

        return JsonResponse(
            {
                "error": "Webhook signature missing."
            },
            status=400,
        )

    # =====================================================
    # VERIFY WEBHOOK HMAC
    # =====================================================

    expected_signature = hmac.new(
        webhook_secret.encode(),
        raw_body,
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(
        expected_signature,
        received_signature,
    ):

        return JsonResponse(
            {
                "error": "Invalid webhook signature."
            },
            status=400,
        )

    # =====================================================
    # PARSE JSON
    # =====================================================

    try:

        payload = json.loads(
            raw_body.decode("utf-8")
        )

    except json.JSONDecodeError:

        return JsonResponse(
            {
                "error": "Invalid JSON payload."
            },
            status=400,
        )

    event = payload.get("event")

    print(
        "RAZORPAY WEBHOOK EVENT:",
        event,
    )

    # =====================================================
    # PAYMENT CAPTURED
    # =====================================================

    if event == "payment.captured":

        try:

            payment_entity = (
                payload
                .get("payload", {})
                .get("payment", {})
                .get("entity", {})
            )

            payment_id = payment_entity.get("id")

            order_id = payment_entity.get("order_id")

            razorpay_status = payment_entity.get("status")

            razorpay_amount = payment_entity.get("amount")

            razorpay_currency = payment_entity.get("currency")

            payment_method = payment_entity.get("method")

            # -------------------------------------------------
            # VALIDATE PAYMENT ID
            # -------------------------------------------------

            if not payment_id:

                return JsonResponse(
                    {
                        "error": "Payment ID missing."
                    },
                    status=400,
                )

            # -------------------------------------------------
            # VALIDATE ORDER ID
            # -------------------------------------------------

            if not order_id:

                return JsonResponse(
                    {
                        "error": "Order ID missing."
                    },
                    status=400,
                )

            # -------------------------------------------------
            # VALIDATE PAYMENT STATUS
            # -------------------------------------------------

            if razorpay_status != "captured":

                return JsonResponse(
                    {
                        "status": "ignored",
                        "reason": "Payment is not captured.",
                    },
                    status=200,
                )

            # -------------------------------------------------
            # VALIDATE AMOUNT
            # -------------------------------------------------

            if razorpay_amount is None:

                return JsonResponse(
                    {
                        "error": "Payment amount missing."
                    },
                    status=400,
                )

            # -------------------------------------------------
            # FIND PAYMENT
            # -------------------------------------------------

            payment = (
                Payment.objects
                .filter(
                    razorpay_order_id=order_id
                )
                .first()
            )

            if not payment:

                return JsonResponse(
                    {
                        "status": "ignored",
                        "reason": "Payment not found",
                    },
                    status=200,
                )

            booking_id = None

            should_send_ticket = False

            # =================================================
            # ATOMIC TRANSACTION
            # =================================================

            with transaction.atomic():

                # -------------------------------------------------
                # LOCK PAYMENT
                # -------------------------------------------------

                locked_payment = (
                    Payment.objects
                    .select_for_update()
                    .get(
                        id=payment.id
                    )
                )

                # -------------------------------------------------
                # LOCK BOOKING
                # -------------------------------------------------

                locked_booking = (
                    Booking.objects
                    .select_for_update()
                    .get(
                        id=locked_payment.booking_id
                    )
                )

                # -------------------------------------------------
                # VERIFY ORDER ID
                # -------------------------------------------------

                if (
                    locked_payment.razorpay_order_id
                    != order_id
                ):

                    return JsonResponse(
                        {
                            "error":
                                "Order ID does not match payment."
                        },
                        status=400,
                    )

                # -------------------------------------------------
                # VERIFY AMOUNT
                # -------------------------------------------------

                expected_amount_paise = int(
                    Decimal(
                        locked_payment.amount
                    )
                    * Decimal("100")
                )

                if (
                    int(razorpay_amount)
                    != expected_amount_paise
                ):

                    return JsonResponse(
                        {
                            "error":
                                "Payment amount mismatch."
                        },
                        status=400,
                    )

                # -------------------------------------------------
                # VERIFY CURRENCY
                # -------------------------------------------------

                if (
                    razorpay_currency
                    != locked_payment.currency
                ):

                    return JsonResponse(
                        {
                            "error":
                                "Payment currency mismatch."
                        },
                        status=400,
                    )

                # -------------------------------------------------
                # IDEMPOTENCY
                # -------------------------------------------------

                if (
                    locked_payment.status
                    == "CAPTURED"
                    and
                    locked_booking.status
                    == "CONFIRMED"
                ):

                    return JsonResponse(
                        {
                            "status":
                                "already_processed"
                        },
                        status=200,
                    )

                # -------------------------------------------------
                # NEVER DOWNGRADE CONFIRMED BOOKING
                # -------------------------------------------------

                if (
                    locked_booking.status
                    == "CONFIRMED"
                ):

                    return JsonResponse(
                        {
                            "status":
                                "already_confirmed"
                        },
                        status=200,
                    )

                # -------------------------------------------------
                # CHECK RESERVATION EXPIRY
                # -------------------------------------------------

                if (
                    locked_booking.status
                    == "PENDING"
                    and
                    locked_booking.reserved_until
                    and
                    locked_booking.reserved_until
                    <= timezone.now()
                ):

                    return JsonResponse(
                        {
                            "status": "ignored",
                            "reason":
                                "Booking reservation expired."
                        },
                        status=200,
                    )

                # -------------------------------------------------
                # UPDATE PAYMENT
                # -------------------------------------------------

                locked_payment.status = "CAPTURED"

                locked_payment.razorpay_payment_id = (
                    payment_id
                )

                locked_payment.payment_method = (
                    payment_method
                )

                locked_payment.save(
                    update_fields=[
                        "status",
                        "razorpay_payment_id",
                        "payment_method",
                        "updated_at",
                    ]
                )

                # -------------------------------------------------
                # CONFIRM BOOKING
                # -------------------------------------------------

                if (
                    locked_booking.status
                    == "PENDING"
                ):

                    locked_booking.status = "CONFIRMED"

                    locked_booking.payment_reference = (
                        payment_id
                    )

                    locked_booking.save(
                        update_fields=[
                            "status",
                            "payment_reference",
                        ]
                    )

                    booking_id = locked_booking.id

                    should_send_ticket = True

            # =====================================================
            # SEND TICKET AFTER DATABASE COMMIT
            # =====================================================

            if (
                booking_id
                and
                should_send_ticket
            ):

                transaction.on_commit(
                    lambda booking_id=booking_id:
                    generate_ticket_and_send_email.delay(
                        booking_id
                    )
                )

            return JsonResponse(
                {
                    "status": "success"
                },
                status=200,
            )

        except Exception as error:

            print(
                "WEBHOOK CAPTURED ERROR:",
                repr(error),
            )

            return JsonResponse(
                {
                    "error":
                        "Webhook processing failed."
                },
                status=500,
            )

    # =====================================================
    # PAYMENT FAILED
    # =====================================================

    if event == "payment.failed":

        try:

            payment_entity = (
                payload
                .get("payload", {})
                .get("payment", {})
                .get("entity", {})
            )

            payment_id = payment_entity.get("id")

            order_id = payment_entity.get("order_id")

            failure_reason = (
                payment_entity.get(
                    "error_description"
                )
                or
                payment_entity.get(
                    "error_reason"
                )
                or
                "Payment failed"
            )

            # -------------------------------------------------
            # VALIDATE ORDER ID
            # -------------------------------------------------

            if not order_id:

                return JsonResponse(
                    {
                        "error": "Order ID missing."
                    },
                    status=400,
                )

            # -------------------------------------------------
            # FIND PAYMENT
            # -------------------------------------------------

            payment = (
                Payment.objects
                .filter(
                    razorpay_order_id=order_id
                )
                .first()
            )

            if not payment:

                return JsonResponse(
                    {
                        "status": "ignored",
                        "reason": "Payment not found",
                    },
                    status=200,
                )

            booking_id = None

            # =================================================
            # ATOMIC TRANSACTION
            # =================================================

            with transaction.atomic():

                # -------------------------------------------------
                # LOCK PAYMENT
                # -------------------------------------------------

                locked_payment = (
                    Payment.objects
                    .select_for_update()
                    .get(
                        id=payment.id
                    )
                )

                # -------------------------------------------------
                # LOCK BOOKING
                # -------------------------------------------------

                locked_booking = (
                    Booking.objects
                    .select_for_update()
                    .get(
                        id=locked_payment.booking_id
                    )
                )

                # -------------------------------------------------
                # NEVER DOWNGRADE CAPTURED PAYMENT
                # -------------------------------------------------

                if (
                    locked_payment.status
                    == "CAPTURED"
                ):

                    return JsonResponse(
                        {
                            "status":
                                "already_captured"
                        },
                        status=200,
                    )

                # -------------------------------------------------
                # MARK PAYMENT FAILED
                # -------------------------------------------------

                locked_payment.status = "FAILED"

                if payment_id:

                    locked_payment.razorpay_payment_id = (
                        payment_id
                    )

                locked_payment.failure_reason = (
                    failure_reason
                )

                locked_payment.save(
                    update_fields=[
                        "status",
                        "razorpay_payment_id",
                        "failure_reason",
                        "updated_at",
                    ]
                )

                # -------------------------------------------------
                # CHECK WHETHER RESERVATION EXPIRED
                # -------------------------------------------------

                if (
                    locked_booking.status
                    == "PENDING"
                    and
                    locked_booking.reserved_until
                    and
                    locked_booking.reserved_until
                    <= timezone.now()
                ):

                    booking_id = locked_booking.id

            # =====================================================
            # RELEASE EXPIRED BOOKING
            # =====================================================

            if booking_id:

                release_booking_seats(
                    Booking.objects.get(
                        id=booking_id
                    ),
                    status="EXPIRED",
                )

            return JsonResponse(
                {
                    "status": "success"
                },
                status=200,
            )

        except Exception as error:

            print(
                "WEBHOOK FAILURE ERROR:",
                repr(error),
            )

            return JsonResponse(
                {
                    "error":
                        "Webhook processing failed."
                },
                status=500,
            )

    # =====================================================
    # ORDER PAID
    # =====================================================

    if event == "order.paid":

        return JsonResponse(
            {
                "status": "acknowledged"
            },
            status=200,
        )

    # =====================================================
    # OTHER EVENTS
    # =====================================================

    return JsonResponse(
        {
            "status": "ignored",
            "event": event,
        },
        status=200,
    )


# =========================================================
# MARK BOOKING AS WATCHED
# =========================================================

@login_required
def mark_booking_watched(
    request,
    booking_id,
):

    booking = get_object_or_404(
        Booking,
        id=booking_id,
        user=request.user,
    )

    if request.method != "POST":

        return redirect(
            "booking_history"
        )

    if timezone.now() < booking.theater.time:

        messages.error(
            request,
            "You can mark the movie as watched only after the show time.",
        )

        return redirect(
            "booking_history"
        )

    if booking.status != "CONFIRMED":

        messages.error(
            request,
            "Only confirmed bookings can be marked as watched.",
        )

        return redirect(
            "booking_history"
        )

    booking.watched = True

    booking.watched_at = timezone.now()

    booking.save(
        update_fields=[
            "watched",
            "watched_at",
        ]
    )

    messages.success(
        request,
        "Movie marked as watched. You can now submit a review.",
    )

    return redirect(
        "booking_history"
    )


# =========================================================
# SUBMIT REVIEW
# =========================================================

@login_required
def submit_review(
    request,
    movie_id,
):

    movie = get_object_or_404(
        Movie,
        id=movie_id,
    )

    if request.method != "POST":

        return redirect(
            "movie_detail",
            movie_id=movie.id,
        )

    watched_booking = (
        Booking.objects
        .filter(
            user=request.user,
            movie=movie,
            watched=True,
            status="CONFIRMED",
        )
        .order_by("-watched_at")
        .first()
    )

    if not watched_booking:

        messages.error(
            request,
            "You can review this movie only after watching it.",
        )

        return redirect(
            "movie_detail",
            movie_id=movie.id,
        )

    if Review.objects.filter(
        user=request.user,
        movie=movie,
    ).exists():

        messages.error(
            request,
            "You have already reviewed this movie.",
        )

        return redirect(
            "movie_detail",
            movie_id=movie.id,
        )

    rating = request.POST.get(
        "rating"
    )

    comment = request.POST.get(
        "comment",
        "",
    ).strip()

    try:

        rating = int(rating)

    except (
        TypeError,
        ValueError,
    ):

        rating = 0

    if rating < 1 or rating > 5:

        messages.error(
            request,
            "Please select a rating between 1 and 5.",
        )

        return redirect(
            "movie_detail",
            movie_id=movie.id,
        )

    if not comment:

        messages.error(
            request,
            "Please write a review.",
        )

        return redirect(
            "movie_detail",
            movie_id=movie.id,
        )

    Review.objects.create(
        user=request.user,
        movie=movie,
        booking=watched_booking,
        rating=rating,
        comment=comment,
        is_verified_viewer=True,
        is_approved=True,
    )

    messages.success(
        request,
        "Your review was submitted successfully.",
    )

    return redirect(
        "movie_detail",
        movie_id=movie.id,
    )


# =========================================================
# EDIT REVIEW
# =========================================================

@login_required
def edit_review(
    request,
    review_id,
):

    review = get_object_or_404(
        Review,
        id=review_id,
        user=request.user,
    )

    if request.method == "POST":

        rating = request.POST.get(
            "rating"
        )

        comment = request.POST.get(
            "comment",
            "",
        ).strip()

        try:

            rating = int(rating)

        except (
            TypeError,
            ValueError,
        ):

            rating = 0

        if rating < 1 or rating > 5:

            messages.error(
                request,
                "Rating must be between 1 and 5.",
            )

            return redirect(
                "movie_detail",
                movie_id=review.movie.id,
            )

        if not comment:

            messages.error(
                request,
                "Review cannot be empty.",
            )

            return redirect(
                "movie_detail",
                movie_id=review.movie.id,
            )

        review.rating = rating

        review.comment = comment

        # Do not allow user to change:
        # - verified status
        # - booking
        # - user
        # - movie

        review.save()

        messages.success(
            request,
            "Review updated successfully.",
        )

        return redirect(
            "movie_detail",
            movie_id=review.movie.id,
        )

    return render(
        request,
        "movies/edit_review.html",
        {
            "review": review,
        },
    )


# =========================================================
# REPORT REVIEW
# =========================================================

@login_required
def report_review(
    request,
    review_id,
):

    review = get_object_or_404(
        Review,
        id=review_id,
    )

    if review.user == request.user:

        messages.error(
            request,
            "You cannot report your own review.",
        )

        return redirect(
            "movie_detail",
            movie_id=review.movie.id,
        )

    if request.method == "POST":

        reason = request.POST.get(
            "reason",
            "other",
        )

        description = request.POST.get(
            "description",
            "",
        ).strip()

        allowed_reasons = dict(
            ReviewReport.REASON_CHOICES
        )

        if reason not in allowed_reasons:

            reason = "other"

        report, created = (
            ReviewReport.objects
            .get_or_create(
                review=review,
                reported_by=request.user,
                defaults={
                    "reason": reason,
                    "description": description,
                },
            )
        )

        if created:

            review.report_count += 1

            review.is_reported = True

            review.save(
                update_fields=[
                    "report_count",
                    "is_reported",
                ]
            )

            messages.success(
                request,
                "Review reported successfully.",
            )

        else:

            messages.info(
                request,
                "You have already reported this review.",
            )

    return redirect(
        "movie_detail",
        movie_id=review.movie.id,
    )


# =========================================================
# DOWNLOAD TICKET
# =========================================================

@login_required
def download_ticket(
    request,
    booking_id,
):

    booking = get_object_or_404(
        Booking,
        id=booking_id,
        user=request.user,
    )

    if not booking.ticket_pdf:

        raise Http404(
            "Ticket PDF is not available yet."
        )

    return FileResponse(
        booking.ticket_pdf.open("rb"),
        as_attachment=True,
        filename=(
            f"{booking.booking_reference}.pdf"
        ),
    )


# =========================================================
# VERIFY TICKET
# =========================================================

def verify_ticket(
    request,
    booking_id,
):

    booking = get_object_or_404(
        Booking.objects
        .select_related(
            "user",
            "movie",
            "theater",
        )
        .prefetch_related(
            "booking_seats__seat"
        ),
        id=booking_id,
    )

    return render(
        request,
        "movies/verify_ticket.html",
        {
            "booking": booking,
        },
    )