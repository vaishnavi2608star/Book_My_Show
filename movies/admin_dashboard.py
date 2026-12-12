
import json
import csv

from datetime import datetime, time, timedelta

from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden, StreamingHttpResponse
from django.db.models import Count, Q, Sum, Prefetch
from django.db.models.functions import (
    TruncDate,
    TruncWeek,
    TruncMonth,
    TruncYear,
    ExtractHour,
)
from django.contrib.auth import get_user_model
from django.utils import timezone
from django.utils.dateparse import parse_date

from .models import Booking, Payment, Theater


# --------------------------------------------------
# 1. ADMIN PERMISSION CHECK
# --------------------------------------------------

def has_dashboard_permission(user):

    return (
        user.is_active
        and user.is_staff
        and (
            user.is_superuser
            or (
                user.has_perm("movies.view_booking")
                and user.has_perm("movies.view_payment")
            )
        )
    )


# --------------------------------------------------
# 2. DATE RANGE FILTER HELPER
# --------------------------------------------------

def apply_date_filter(queryset, field_name, start_date, end_date):

    if start_date:
        start_datetime = timezone.make_aware(
            datetime.combine(start_date, time.min)
        )

        queryset = queryset.filter(
            **{f"{field_name}__gte": start_datetime}
        )

    if end_date:
        next_day = end_date + timedelta(days=1)

        end_datetime = timezone.make_aware(
            datetime.combine(next_day, time.min)
        )

        queryset = queryset.filter(
            **{f"{field_name}__lt": end_datetime}
        )

    return queryset


# --------------------------------------------------
# 3. ADMIN ANALYTICS DASHBOARD
# --------------------------------------------------

@login_required
def admin_dashboard(request):

    # Check admin permissions
    if not has_dashboard_permission(request.user):
        return HttpResponseForbidden(
            "You are not authorized to access this dashboard."
        )

    # Get date filters
    start_date_input = request.GET.get("start_date", "")
    end_date_input = request.GET.get("end_date", "")

    start_date = parse_date(start_date_input) if start_date_input else None
    end_date = parse_date(end_date_input) if end_date_input else None

    # Validate date range
    if start_date and end_date and start_date > end_date:
        start_date, end_date = end_date, start_date

    # Booking and payment querysets
    bookings = Booking.objects.all()

    payments = Payment.objects.filter(
        status="CAPTURED"
    )

    # Apply date filters
    bookings = apply_date_filter(
        bookings,
        "booked_at",
        start_date,
        end_date
    )

    payments = apply_date_filter(
        payments,
        "created_at",
        start_date,
        end_date
    )

    # --------------------------------------------------
    # 4. BOOKING STATISTICS
    # --------------------------------------------------

    booking_stats = bookings.aggregate(
        total_bookings=Count("id"),
        confirmed_bookings=Count(
            "id",
            filter=Q(status="CONFIRMED")
        ),
    )

    total_bookings = booking_stats["total_bookings"]

    confirmed_bookings = booking_stats["confirmed_bookings"]

    other_bookings = total_bookings - confirmed_bookings

    # --------------------------------------------------
    # 5. REVENUE STATISTICS
    # --------------------------------------------------

    revenue_stats = payments.aggregate(
        total_revenue=Sum("amount")
    )

    total_revenue = revenue_stats["total_revenue"] or 0

    # Daily Revenue
    daily_revenue = (
        payments
        .annotate(period=TruncDate("created_at"))
        .values("period")
        .annotate(revenue=Sum("amount"))
        .order_by("period")
    )

    # Weekly Revenue
    weekly_revenue = (
        payments
        .annotate(period=TruncWeek("created_at"))
        .values("period")
        .annotate(revenue=Sum("amount"))
        .order_by("period")
    )

    # Monthly Revenue
    monthly_revenue = (
        payments
        .annotate(period=TruncMonth("created_at"))
        .values("period")
        .annotate(revenue=Sum("amount"))
        .order_by("period")
    )

    # Yearly Revenue
    yearly_revenue = (
        payments
        .annotate(period=TruncYear("created_at"))
        .values("period")
        .annotate(revenue=Sum("amount"))
        .order_by("period")
    )

    # --------------------------------------------------
    # 6. TOTAL REGISTERED USERS
    # --------------------------------------------------

    User = get_user_model()

    # All-time registered users
    total_users = User.objects.count()

    # --------------------------------------------------
    # 7. DAILY BOOKING TRENDS
    # --------------------------------------------------

    booking_trends = (
        bookings
        .annotate(day=TruncDate("booked_at"))
        .values("day")
        .annotate(total=Count("id"))
        .order_by("day")
    )

    trend_labels = [
        item["day"].strftime("%d %b")
        for item in booking_trends
    ]

    trend_data = [
        item["total"]
        for item in booking_trends
    ]

    # --------------------------------------------------
    # 8. THEATER OCCUPANCY
    # --------------------------------------------------

    # Filter theaters using the actual show date
    theaters = apply_date_filter(
        Theater.objects.all(),
        "time",
        start_date,
        end_date
    )

    theaters = (
        theaters
        .annotate(
            total_seats=Count("seats", distinct=True),

            booked_seats=Count(
                "seats__booking_seat",
                filter=Q(
                    seats__booking_seat__booking__status="CONFIRMED"
                ),
                distinct=True,
            ),
        )
        .select_related("movie")
        .order_by("name", "time")
    )

    theater_occupancy = []

    for theater in theaters:

        if theater.total_seats > 0:
            occupancy = (
                theater.booked_seats / theater.total_seats
            ) * 100
        else:
            occupancy = 0

        theater_occupancy.append({
            "theater_name": theater.name,
            "movie_name": theater.movie.name,
            "show_time": theater.time,
            "total_seats": theater.total_seats,
            "booked_seats": theater.booked_seats,
            "occupancy": round(occupancy, 2),
        })

    # --------------------------------------------------
    # 9. MOST BOOKED MOVIES
    # --------------------------------------------------

    most_booked_movies = (
        bookings
        .filter(status="CONFIRMED")
        .values("movie__name")
        .annotate(total_bookings=Count("id"))
        .order_by("-total_bookings")[:10]
    )

    # --------------------------------------------------
    # 10. TOP-PERFORMING THEATERS
    # --------------------------------------------------

    top_theaters = (
        bookings
        .filter(status="CONFIRMED")
        .values("theater__name")
        .annotate(total_bookings=Count("id"))
        .order_by("-total_bookings")[:10]
    )

    # --------------------------------------------------
    # 11. PEAK BOOKING HOURS
    # --------------------------------------------------

    peak_booking_hours = (
        bookings
        .annotate(hour=ExtractHour("booked_at"))
        .values("hour")
        .annotate(total_bookings=Count("id"))
        .order_by("-total_bookings")
    )

    # --------------------------------------------------
    # 12. CANCELLATION STATISTICS
    # --------------------------------------------------

    cancellation_stats = bookings.aggregate(
        cancelled_bookings=Count(
            "id",
            filter=Q(status="CANCELLED")
        ),
        failed_bookings=Count(
            "id",
            filter=Q(status="FAILED")
        ),
    )

    # --------------------------------------------------
    # 13. REFUND STATISTICS
    # --------------------------------------------------

    refund_payments = Payment.objects.filter(
        status__in=[
            "REFUNDED",
            "REFUND_PENDING",
            "REFUND_FAILED",
        ]
    )

    refund_payments = apply_date_filter(
        refund_payments,
        "refunded_at",
        start_date,
        end_date
    )

    refund_stats = refund_payments.aggregate(
        refunded_payments=Count(
            "id",
            filter=Q(status="REFUNDED")
        ),
        pending_refunds=Count(
            "id",
            filter=Q(status="REFUND_PENDING")
        ),
        failed_refunds=Count(
            "id",
            filter=Q(status="REFUND_FAILED")
        ),
    )

    # --------------------------------------------------
    # 14. USER GROWTH REPORTS
    # --------------------------------------------------

    user_records = User.objects.all()

    user_records = apply_date_filter(
        user_records,
        "date_joined",
        start_date,
        end_date
    )

    # Daily User Registrations
    daily_user_growth = (
        user_records
        .annotate(period=TruncDate("date_joined"))
        .values("period")
        .annotate(total_users=Count("id"))
        .order_by("period")
    )

    # Monthly User Registrations
    monthly_user_growth = (
        user_records
        .annotate(period=TruncMonth("date_joined"))
        .values("period")
        .annotate(total_users=Count("id"))
        .order_by("period")
    )

    # Yearly User Registrations
    yearly_user_growth = (
        user_records
        .annotate(period=TruncYear("date_joined"))
        .values("period")
        .annotate(total_users=Count("id"))
        .order_by("period")

    )

    # --------------------------------------------------
    # 15. DASHBOARD CONTEXT
    # --------------------------------------------------

    context = {
        "start_date": start_date_input,
        "end_date": end_date_input,

        "total_bookings": total_bookings,
        "confirmed_bookings": confirmed_bookings,
        "other_bookings": other_bookings,
        "total_revenue": total_revenue,
        "total_users": total_users,

        # Booking Trends
        "trend_labels": json.dumps(trend_labels),
        "trend_data": json.dumps(trend_data),

        # Revenue Reports
        "daily_revenue": list(daily_revenue),
        "weekly_revenue": list(weekly_revenue),
        "monthly_revenue": list(monthly_revenue),
        "yearly_revenue": list(yearly_revenue),

        # Theater Occupancy
        "theater_occupancy": theater_occupancy,

        # Most Booked Movies
        "most_booked_movies": most_booked_movies,

        # Top Theaters
        "top_theaters": top_theaters,

        # Peak Booking Hours
        "peak_booking_hours": peak_booking_hours,

        # Cancellation Statistics
        "cancelled_bookings": cancellation_stats["cancelled_bookings"],
        "failed_bookings": cancellation_stats["failed_bookings"],

        # Refund Statistics
        "refunded_payments": refund_stats["refunded_payments"],
        "pending_refunds": refund_stats["pending_refunds"],
        "failed_refunds": refund_stats["failed_refunds"],

        # User Growth
        "daily_user_growth": list(daily_user_growth),
        "monthly_user_growth": list(monthly_user_growth),
        "yearly_user_growth": list(yearly_user_growth),
    }

    return render(
        request,
        "movies/admin_dashboard.html",
        context
    )


# --------------------------------------------------
# 16. CSV STREAMING HELPER
# --------------------------------------------------

class Echo:

    def write(self, value):
        return value


# --------------------------------------------------
# 17. STREAMING CSV EXPORT
# --------------------------------------------------

@login_required
def export_dashboard_csv(request):

    # Check admin permissions
    if not has_dashboard_permission(request.user):
        return HttpResponseForbidden(
            "You are not authorized to export this report."
        )

    # Get date filters
    start_date_input = request.GET.get("start_date", "")
    end_date_input = request.GET.get("end_date", "")

    start_date = parse_date(start_date_input) if start_date_input else None
    end_date = parse_date(end_date_input) if end_date_input else None

    # Validate date range
    if start_date and end_date and start_date > end_date:
        start_date, end_date = end_date, start_date

    # Fetch captured payments
    captured_payments = Payment.objects.filter(
        status="CAPTURED"
    ).order_by("created_at", "id")

    # Prefetch captured payments for bookings
    payment_prefetch = Prefetch(
        "payments",
        queryset=captured_payments,
        to_attr="captured_payments"
    )

    # Fetch bookings efficiently
    bookings = (
        Booking.objects
        .select_related("user", "movie", "theater")
        .prefetch_related(payment_prefetch)
        .order_by("id")
    )

    # Apply date filters
    bookings = apply_date_filter(
        bookings,
        "booked_at",
        start_date,
        end_date
    )

    # Create CSV writer
    pseudo_buffer = Echo()
    writer = csv.writer(pseudo_buffer)

    # Generate CSV rows progressively
    def generate_csv():

        # CSV Header
        yield writer.writerow([
            "Booking ID",
            "Booking Reference",
            "User",
            "Movie",
            "Theater",
            "Booking Date",
            "Booking Status",
            "Payment Amount",
            "Payment Status",
        ])

        # Export records in batches
        for booking in bookings.iterator(chunk_size=1000):

            # Select the latest captured payment
            payment = (
                booking.captured_payments[-1]
                if booking.captured_payments
                else None
            )

            yield writer.writerow([
                booking.id,
                booking.booking_reference,
                booking.user.username,
                booking.movie.name,
                booking.theater.name,
                booking.booked_at.strftime("%d-%m-%Y %H:%M"),
                booking.status,
                payment.amount if payment else 0,
                payment.status if payment else "NO PAYMENT",
            ])

    # Return streaming CSV response
    response = StreamingHttpResponse(
        generate_csv(),
        content_type="text/csv",
    )

    response["Content-Disposition"] = (
        'attachment; filename="bookmyseat_report.csv"'
    )

    return response
