
from io import BytesIO

import qrcode
from datetime import timedelta
from django.db.models import Q
from celery import shared_task

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.mail import EmailMessage
from django.urls import reverse

from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.utils import ImageReader

from .models import Booking, TicketEmailOutbox
from django.utils import timezone

# =========================================================
# GENERATE TICKET PDF AND SEND EMAIL
# =========================================================

@shared_task(
    bind=True,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_backoff_max=600,
    retry_jitter=True,
    max_retries=5,
)
def generate_ticket_and_send_email(self, booking_id):

    # =====================================================
    # GET BOOKING
    # =====================================================

    booking = (
        Booking.objects
        .select_related(
            "user",
            "movie",
            "theater",
        )
        .get(id=booking_id)
    )
    # =====================================================
    # CHECK EMAIL OUTBOX
    # =====================================================

    outbox, created = TicketEmailOutbox.objects.get_or_create(
        booking=booking
    )

    # Do not send the same completed outbox again.
    if outbox.status == "SENT":
        return (
            f"Ticket email already sent for "
            f"{booking.booking_reference}"
        )

    # Record this delivery attempt.
    outbox.attempts += 1
    outbox.last_dispatched_at = timezone.now()
    outbox.last_error = ""

    outbox.save(
        update_fields=[
            "attempts",
            "last_dispatched_at",
            "last_error",
            "updated_at",
        ]
    )
    # =====================================================
    # CHECK BOOKING STATUS
    # =====================================================

    if booking.status != "CONFIRMED":
        return (
            f"Booking {booking.booking_reference} "
            f"is not confirmed. Ticket not generated."
        )

    # =====================================================
    # GET CAPTURED PAYMENT
    # =====================================================

    captured_payment = booking.payments.filter(
        status="CAPTURED",
        razorpay_payment_id=booking.payment_reference,
    ).first()

    if not captured_payment:
        raise ValueError(
            "No captured payment found for this booking."
        )

    # =====================================================
    # CHECK USER EMAIL
    # =====================================================

    user_email = booking.user.email

    if not user_email:
        raise ValueError(
            "User does not have an email address."
        )

    # =====================================================
    # GET BOOKED SEATS
    # =====================================================

    booking_seats = (
        booking.booking_seats
        .select_related("seat")
        .all()
    )

    seat_numbers = [
        booking_seat.seat.seat_number
        for booking_seat in booking_seats
    ]

    if not seat_numbers:
        raise ValueError(
            "No seats found for this booking."
        )

    # =====================================================
    # GET ACTUAL PAYMENT AMOUNT
    # =====================================================

    total_price = captured_payment.amount

    # =====================================================
    # CHECK EXISTING TICKET PDF
    # =====================================================

    if (
        booking.ticket_pdf
        and booking.ticket_pdf.name
        and booking.ticket_pdf.storage.exists(
            booking.ticket_pdf.name
        )
    ):

        # Reuse existing PDF during an email retry.
        with booking.ticket_pdf.open("rb") as ticket_file:
            pdf_content = ticket_file.read()

        filename = booking.ticket_pdf.name.split("/")[-1]

    else:

        # =================================================
        # CREATE TICKET VERIFICATION URL
        # =================================================

        verification_path = reverse(
            "verify_ticket",
            kwargs={
                "booking_id": booking.id
            }
        )

        verification_url = (
            f"{settings.SITE_URL.rstrip('/')}"
            f"{verification_path}"
        )

        # =================================================
        # GENERATE QR CODE
        # =================================================

        qr_image = qrcode.make(
            verification_url
        )

        qr_buffer = BytesIO()

        qr_image.save(
            qr_buffer,
            format="PNG"
        )

        qr_buffer.seek(0)

        # =================================================
        # CREATE PDF
        # =================================================

        pdf_buffer = BytesIO()

        pdf = canvas.Canvas(
            pdf_buffer,
            pagesize=A4
        )

        width, height = A4

        # =================================================
        # HEADER
        # =================================================

        pdf.setFillColor(
            colors.HexColor("#e50914")
        )

        pdf.rect(
            0,
            height - 90,
            width,
            90,
            fill=1,
            stroke=0
        )

        pdf.setFillColor(colors.white)

        pdf.setFont(
            "Helvetica-Bold",
            26
        )

        pdf.drawString(
            50,
            height - 55,
            "BookMySeat"
        )

        pdf.setFont(
            "Helvetica-Bold",
            16
        )

        pdf.drawRightString(
            width - 50,
            height - 55,
            "BOOKING CONFIRMED"
        )

        # =================================================
        # BOOKING INFORMATION
        # =================================================

        y = height - 130

        pdf.setFillColor(colors.black)

        pdf.setFont(
            "Helvetica-Bold",
            12
        )

        pdf.drawString(
            50,
            y,
            "Booking Details"
        )

        y -= 25

        pdf.setFont(
            "Helvetica",
            11
        )

        pdf.drawString(
            50,
            y,
            f"Booking ID: {booking.id}"
        )

        y -= 20

        pdf.drawString(
            50,
            y,
            f"Booking Reference: {booking.booking_reference}"
        )

        y -= 20

        pdf.drawString(
            50,
            y,
            f"Payment Reference: {booking.payment_reference or 'N/A'}"
        )

        # =================================================
        # MOVIE AND THEATER DETAILS
        # =================================================

        y -= 40

        pdf.setFont(
            "Helvetica-Bold",
            12
        )

        pdf.drawString(
            50,
            y,
            "Movie Details"
        )

        y -= 25

        pdf.setFont(
            "Helvetica",
            11
        )

        pdf.drawString(
            50,
            y,
            f"Movie: {booking.movie.name}"
        )

        y -= 20

        pdf.drawString(
            50,
            y,
            f"Theater: {booking.theater.name}"
        )

        y -= 20

        pdf.drawString(
            50,
            y,
            f"Screen: {booking.theater.screen_name or 'Not assigned'}"
        )

        y -= 20

        pdf.drawString(
            50,
            y,
            f"City: {booking.theater.city}"
        )

        y -= 20

        pdf.drawString(
            50,
            y,
            (
                "Show Time: "
                f"{booking.theater.time.strftime('%d %b %Y, %I:%M %p')}"
            )
        )

        y -= 20

        pdf.drawString(
            50,
            y,
            f"Ticket Price: INR {booking.theater.ticket_price}"
        )

        # =================================================
        # SEAT DETAILS
        # =================================================

        y -= 40

        pdf.setFont(
            "Helvetica-Bold",
            12
        )

        pdf.drawString(
            50,
            y,
            "Seat Details"
        )

        y -= 25

        pdf.setFont(
            "Helvetica",
            11
        )

        seats_text = ", ".join(seat_numbers)

        pdf.drawString(
            50,
            y,
            f"Seats: {seats_text}"
        )

        y -= 25

        pdf.setFont(
            "Helvetica-Bold",
            12
        )

        pdf.drawString(
            50,
            y,
            f"Total Amount: INR {total_price}"
        )

        # =================================================
        # QR CODE
        # =================================================

        qr_reader = ImageReader(
            qr_buffer
        )

        pdf.drawImage(
            qr_reader,
            width - 190,
            height - 390,
            width=120,
            height=120
        )

        pdf.setFont(
            "Helvetica",
            9
        )

        pdf.drawCentredString(
            width - 130,
            height - 405,
            "Scan to verify ticket"
        )

        # =================================================
        # FOOTER
        # =================================================

        pdf.setStrokeColor(colors.grey)

        pdf.line(
            50,
            70,
            width - 50,
            70
        )

        pdf.setFont(
            "Helvetica",
            9
        )

        pdf.setFillColor(colors.grey)

        pdf.drawCentredString(
            width / 2,
            50,
            "Thank you for booking with BookMySeat!"
        )

        pdf.drawCentredString(
            width / 2,
            35,
            "Please carry this ticket for verification."
        )

        # =================================================
        # SAVE PDF TO BUFFER
        # =================================================

        pdf.save()

        pdf_buffer.seek(0)

        pdf_content = pdf_buffer.getvalue()

        # =================================================
        # SAVE PDF TO BOOKING
        # =================================================

        filename = (
            f"ticket_{booking.booking_reference}.pdf"
        )

        booking.ticket_pdf.save(
            filename,
            ContentFile(pdf_content),
            save=True
        )

    # =====================================================
    # PREPARE EMAIL
    # =====================================================

    email = EmailMessage(
        subject=(
            f"Booking Confirmed - "
            f"{booking.booking_reference}"
        ),
        body=(
            f"Hello {booking.user.username},\n\n"
            "Your movie booking has been successfully confirmed.\n\n"
            f"Movie: {booking.movie.name}\n"
            f"Theater: {booking.theater.name}\n"
            f"Screen: {booking.theater.screen_name or 'Not assigned'}\n"
            f"City: {booking.theater.city}\n"
            f"Show Time: "
            f"{booking.theater.time.strftime('%d %b %Y, %I:%M %p')}\n"
            f"Seats: {', '.join(seat_numbers)}\n"
            f"Booking Reference: {booking.booking_reference}\n"
            f"Payment Reference: {booking.payment_reference or 'N/A'}\n"
            f"Total Amount: INR {total_price}\n\n"
            "Your ticket PDF is attached to this email.\n\n"
            "Thank you for using BookMySeat!"
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[user_email],
    )

    # =====================================================
    # ATTACH PDF
    # =====================================================

    email.attach(
        filename,
        pdf_content,
        "application/pdf"
    )

    # =====================================================
    # SEND EMAIL
    # =====================================================

    # =====================================================
    # SEND EMAIL WITH ERROR TRACKING
    # =====================================================

    try:

        email.send(
            fail_silently=False
        )

    except Exception as error:

        outbox.last_error = str(error)

        outbox.save(
            update_fields=[
                "last_error",
                "updated_at",
            ]
        )

        # Re-raise so Celery automatically retries.
        raise

    # =====================================================
    # MARK EMAIL AS SENT
    # =====================================================

    outbox.status = "SENT"
    outbox.last_error = ""

    outbox.save(
        update_fields=[
            "status",
            "last_error",
            "updated_at",
        ]
    )

    # =====================================================
    # TASK SUCCESS
    # =====================================================

    return (
        f"Ticket generated and email sent "
        f"for booking {booking.booking_reference}"
    )

# =========================================================
# AUTOMATICALLY RELEASE EXPIRED BOOKINGS
# =========================================================

@shared_task
def release_expired_bookings_task():

    from .views import release_expired_bookings

    release_expired_bookings()

    return "Expired bookings checked successfully."
# =========================================================
# RECOVER PENDING TICKET EMAILS
# =========================================================

@shared_task
def recover_pending_ticket_emails():

    pending_outboxes = TicketEmailOutbox.objects.filter(
        status="PENDING"
    )

    dispatched_count = 0

    for outbox in pending_outboxes:

        # Avoid repeatedly dispatching recently attempted emails.
        if (
            outbox.last_dispatched_at
            and outbox.last_dispatched_at
            > timezone.now() - timedelta(minutes=10)
        ):
            continue

        generate_ticket_and_send_email.delay(
            outbox.booking_id
        )

        outbox.last_dispatched_at = timezone.now()

        outbox.save(
            update_fields=[
                "last_dispatched_at",
                "updated_at",
            ]
        )

        dispatched_count += 1

    return (
        f"{dispatched_count} pending ticket emails dispatched."
    )
