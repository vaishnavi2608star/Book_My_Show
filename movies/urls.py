from django.urls import path
from . import views, admin_dashboard


urlpatterns = [

    # =========================================================
    # MOVIE PAGES
    # =========================================================

    path(
        "",
        views.movie_list,
        name="movie_list"
    ),
    path(
    "admin-dashboard/",
    admin_dashboard.admin_dashboard,
    name="admin_dashboard"
),
    path("admin-dashboard/export-csv/", admin_dashboard.export_dashboard_csv, name="export_dashboard_csv"),
    path(
        "movie/<int:movie_id>/",
        views.movie_detail,
        name="movie_detail"
    ),
    path(
    "theater/<int:theater_id>/live-seat-status/",
    views.live_seat_status,
    name="live_seat_status",
),
path(
    "booking/<int:booking_id>/change-seats/",
    views.edit_booking_seats,
    name="edit_booking_seats",
),

path(
    "booking/<int:booking_id>/change-seats/submit/",
    views.change_seats,
    name="change_seats",
),

    # =========================================================
    # REVIEWS
    # =========================================================

    path(
        "movie/<int:movie_id>/review/",
        views.submit_review,
        name="submit_review"
    ),

    path(
        "review/<int:review_id>/edit/",
        views.edit_review,
        name="edit_review"
    ),

    path(
        "review/<int:review_id>/report/",
        views.report_review,
        name="report_review"
    ),


    # =========================================================
    # THEATERS
    # =========================================================

    path(
        "<int:movie_id>/theaters/",
        views.theater_list,
        name="theater_list"
    ),


    # =========================================================
    # SEAT BOOKING
    # =========================================================

    path(
        "theater/<int:theater_id>/seats/book/",
        views.book_seats,
        name="book_seats"
    ),


    # =========================================================
    # PAYMENT
    # =========================================================

    path(
        "payment/verify/",
        views.verify_payment,
        name="verify_payment"
    ),

    path(
    "payment/cancel/<int:booking_id>/",
    views.cancel_payment,
    name="cancel_payment",
    ),

    path(
        "payment/retry/<int:booking_id>/",
        views.retry_payment,
        name="retry_payment"
    ),

    path(
        "payment/webhook/",
        views.razorpay_webhook,
        name="razorpay_webhook"
    ),


    # =========================================================
    # BOOKING CONFIRMATION
    # =========================================================

    path(
        "booking/<int:booking_id>/confirmation/",
        views.booking_confirmation,
        name="booking_confirmation"
    ),


    # =========================================================
    # MARK WATCHED
    # =========================================================

    path(
        "booking/<int:booking_id>/watched/",
        views.mark_booking_watched,
        name="mark_booking_watched"
    ),


    # =========================================================
    # DOWNLOAD TICKET
    # =========================================================

    path(
        "booking/<int:booking_id>/ticket/",
        views.download_ticket,
        name="download_ticket"
    ),


    # =========================================================
    # VERIFY TICKET
    # =========================================================

    path(
        "booking/<int:booking_id>/verify/",
        views.verify_ticket,
        name="verify_ticket"
    ),


    # =========================================================
    # BOOKING HISTORY
    # =========================================================

    path(
        "bookings/",
        views.booking_history,
        name="booking_history"
    ),
]
