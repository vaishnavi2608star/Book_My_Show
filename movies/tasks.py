from celery import shared_task
from django.core.mail import EmailMessage
from django.core.files.base import ContentFile
from django.urls import reverse
from django.conf import settings

from io import BytesIO

from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.utils import ImageReader

import qrcode

from .models import Booking


# =========================================================
# GENERATE TICKET + SEND EMAIL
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
    # CHECK BOOKING STATUS
    # =====================================================

    if booking.status != "CONFIRMED":
        return (
            f"Booking {booking.booking_reference} "
            f"is not confirmed. Ticket not generated."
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

    # =====================================================
    # CALCULATE TOTAL PRICE
    # =====================================================

    total_price = (
        len(seat_numbers)
        * booking.theater.ticket_price
    )

    # =====================================================
    # CREATE TICKET VERIFICATION URL
    # =====================================================

    verification_path = reverse(
        "verify_ticket",
        kwargs={
            "booking_id": booking.id
        }
    )

    verification_url = (
        f"{settings.SITE_URL}{verification_path}"
    )

    # =====================================================
    # GENERATE QR CODE
    # =====================================================

    qr_image = qrcode.make(
        verification_url
    )

    qr_buffer = BytesIO()

    qr_image.save(
        qr_buffer,
        format="PNG"
    )

    qr_buffer.seek(0)

    # =====================================================
    # CREATE PDF
    # =====================================================

    pdf_buffer = BytesIO()

    pdf = canvas.Canvas(
        pdf_buffer,
        pagesize=A4
    )

    width, height = A4

    # =====================================================
    # HEADER
    # =====================================================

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

    # =====================================================
    # BOOKING INFORMATION
    # =====================================================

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
        f"Booking Reference: "
        f"{booking.booking_reference}"
    )

    y -= 20

    pdf.drawString(
        50,
        y,
        f"Payment Reference: "
        f"{booking.payment_reference or 'N/A'}"
    )

    # =====================================================
    # MOVIE DETAILS
    # =====================================================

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
        f"City: {booking.theater.city}"
    )

    y -= 20

    pdf.drawString(
        50,
        y,
        f"Show Time: "
        f"{booking.theater.time.strftime('%d %b %Y, %I:%M %p')}"
    )

    y -= 20

    pdf.drawString(
        50,
        y,
        f"Ticket Price: "
        f"₹{booking.theater.ticket_price}"
    )

    # =====================================================
    # SEAT DETAILS
    # =====================================================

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

    seats_text = (
        ", ".join(seat_numbers)
        if seat_numbers
        else "N/A"
    )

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
        f"Total Amount: ₹{total_price}"
    )

    # =====================================================
    # QR CODE
    # =====================================================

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

    # =====================================================
    # FOOTER
    # =====================================================

    pdf.setStrokeColor(
        colors.grey
    )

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

    pdf.setFillColor(
        colors.grey
    )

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

    # =====================================================
    # SAVE PDF TO BUFFER
    # =====================================================

    pdf.save()

    pdf_buffer.seek(0)

    pdf_content = pdf_buffer.getvalue()

    # =====================================================
    # SAVE PDF TO BOOKING
    # =====================================================

    filename = (
        f"ticket_{booking.booking_reference}.pdf"
    )

    booking.ticket_pdf.save(
        filename,
        ContentFile(pdf_content),
        save=True
    )

    # =====================================================
    # SEND EMAIL
    # =====================================================

    email = EmailMessage(
        subject=(
            f"Booking Confirmed - "
            f"{booking.booking_reference}"
        ),
        body=(
            f"Hello {booking.user.username},\n\n"

            f"Your movie booking has been "
            f"successfully confirmed.\n\n"

            f"Movie: {booking.movie.name}\n"
            f"Theater: {booking.theater.name}\n"
            f"City: {booking.theater.city}\n"
            f"Show Time: "
            f"{booking.theater.time.strftime('%d %b %Y, %I:%M %p')}\n"
            f"Seats: {seats_text}\n"
            f"Booking Reference: "
            f"{booking.booking_reference}\n"
            f"Payment Reference: "
            f"{booking.payment_reference or 'N/A'}\n"
            f"Total Amount: ₹{total_price}\n\n"

            f"Your ticket PDF is attached to this email.\n\n"

            f"Thank you for using BookMySeat!"
        ),
        to=[
            user_email
        ],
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

    email.send(
        fail_silently=False
    )

    # =====================================================
    # TASK SUCCESS
    # =====================================================

    return (
        f"Ticket generated and email sent "
        f"for booking "
        f"{booking.booking_reference}"
    )