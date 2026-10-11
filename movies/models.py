from django.db import models
from django.contrib.auth.models import User
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db.models import Avg
import re


# =========================================================
# GENRE
# =========================================================

class Genre(models.Model):

    name = models.CharField(
        max_length=100,
        unique=True
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


# =========================================================
# LANGUAGE
# =========================================================

class Language(models.Model):

    name = models.CharField(
        max_length=100,
        unique=True
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


# =========================================================
# CAST MEMBER
# =========================================================

class CastMember(models.Model):

    name = models.CharField(
        max_length=255
    )

    photo = models.ImageField(
        upload_to="cast/",
        blank=True,
        null=True
    )

    role = models.CharField(
        max_length=100,
        blank=True,
        null=True
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        if self.role:
            return f"{self.name} ({self.role})"

        return self.name


# =========================================================
# MOVIE
# =========================================================

class Movie(models.Model):

    AGE_CERTIFICATION_CHOICES = [
        ("U", "U"),
        ("UA", "UA"),
        ("A", "A"),
        ("S", "S"),
    ]

    name = models.CharField(
        max_length=255
    )

    image = models.ImageField(
        upload_to="movies/"
    )

    description = models.TextField(
        blank=True,
        null=True
    )

    genre = models.ManyToManyField(
        Genre,
        related_name="movies",
        blank=True
    )

    language = models.ManyToManyField(
        Language,
        related_name="movies",
        blank=True
    )

    cast = models.ManyToManyField(
        CastMember,
        related_name="movies",
        blank=True
    )

    trailer_url = models.URLField(
        blank=True,
        null=True,
        help_text="Enter a YouTube trailer URL."
    )

    age_certification = models.CharField(
        max_length=10,
        choices=AGE_CERTIFICATION_CHOICES,
        default="U"
    )

    duration = models.PositiveIntegerField(
        help_text="Duration in minutes",
        default=120
    )

    release_date = models.DateField(
        null=True,
        blank=True
    )

    rating = models.DecimalField(
        max_digits=3,
        decimal_places=1,
        default=0.0,
        validators=[
            MinValueValidator(0),
            MaxValueValidator(5)
        ]
    )

    popularity = models.IntegerField(
        default=0
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    # -----------------------------------------------------
    # CALCULATE AVERAGE RATING
    # -----------------------------------------------------

    def average_rating(self):

        average = self.reviews.filter(
            is_approved=True
        ).aggregate(
            Avg("rating")
        )["rating__avg"]

        if average is None:
            return 0

        return round(float(average), 1)

    # -----------------------------------------------------
    # SECURE YOUTUBE EMBED URL
    # -----------------------------------------------------

    def youtube_embed_url(self):

        if not self.trailer_url:
            return None

        url = self.trailer_url.strip()

        patterns = [
            r"(?:https?://)?(?:www\.)?youtube\.com/watch\?v=([A-Za-z0-9_-]{11})",
            r"(?:https?://)?(?:www\.)?youtube\.com/embed/([A-Za-z0-9_-]{11})",
            r"(?:https?://)?youtu\.be/([A-Za-z0-9_-]{11})",
            r"(?:https?://)?(?:www\.)?youtube-nocookie\.com/embed/([A-Za-z0-9_-]{11})",
        ]

        for pattern in patterns:

            match = re.search(
                pattern,
                url
            )

            if match:

                video_id = match.group(1)

                return (
                    "https://www.youtube-nocookie.com/embed/"
                    + video_id
                )

        return None

    def __str__(self):
        return self.name


# =========================================================
# MOVIE POSTER
# =========================================================

class MoviePoster(models.Model):

    movie = models.ForeignKey(
        Movie,
        on_delete=models.CASCADE,
        related_name="posters"
    )

    image = models.ImageField(
        upload_to="movie_posters/",
        blank=True,
        null=True
    )

    uploaded_at = models.DateTimeField(
        auto_now_add=True
    )

    class Meta:
        ordering = ["-uploaded_at"]

    def __str__(self):
        return f"{self.movie.name} Poster"


# =========================================================
# THEATER
# =========================================================

class Theater(models.Model):

    name = models.CharField(
        max_length=255
    )

    movie = models.ForeignKey(
        Movie,
        on_delete=models.CASCADE,
        related_name="theaters"
    )

    time = models.DateTimeField()

    city = models.CharField(
        max_length=100,
        default="Nashik"
    )

    ticket_price = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=200
    )

    def __str__(self):

        return (
            f"{self.name} - "
            f"{self.movie.name} at "
            f"{self.time}"
        )


# =========================================================
# SEAT
# =========================================================

class Seat(models.Model):

    theater = models.ForeignKey(
        Theater,
        on_delete=models.CASCADE,
        related_name="seats"
    )

    seat_number = models.CharField(
        max_length=10
    )

    is_booked = models.BooleanField(
        default=False
    )

    class Meta:

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "theater",
                    "seat_number"
                ],
                name="unique_seat_per_theater"
            )
        ]

        ordering = ["seat_number"]

    def __str__(self):

        return (
            f"{self.theater.name} - "
            f"{self.seat_number}"
        )


# =========================================================
# BOOKING
# =========================================================

class Booking(models.Model):

    STATUS_CHOICES = [
        ("PENDING", "Pending Payment"),
        ("CONFIRMED", "Confirmed"),
        ("FAILED", "Payment Failed"),
        ("CANCELLED", "Cancelled"),
        ("EXPIRED", "Expired"),
    ]

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE
    )

    movie = models.ForeignKey(
        Movie,
        on_delete=models.CASCADE
    )

    theater = models.ForeignKey(
        Theater,
        on_delete=models.CASCADE
    )

    booking_reference = models.CharField(
        max_length=20,
        unique=True
    )

    payment_reference = models.CharField(
        max_length=50,
        null=True,
        blank=True
    )

    ticket_pdf = models.FileField(
        upload_to="tickets/",
        null=True,
        blank=True
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="PENDING"
    )

    # Temporary reservation timeout
    reserved_until = models.DateTimeField(
        null=True,
        blank=True
    )

    booked_at = models.DateTimeField(
        auto_now_add=True
    )

    watched = models.BooleanField(
        default=False
    )

    watched_at = models.DateTimeField(
        null=True,
        blank=True
    )

    def __str__(self):

        return (
            f"{self.booking_reference} - "
            f"{self.user.username}"
        )


# =========================================================
# PAYMENT
# =========================================================

class Payment(models.Model):

    STATUS_CHOICES = [
        ("CREATED", "Created"),
        ("PENDING", "Pending"),
        ("AUTHORIZED", "Authorized"),
        ("CAPTURED", "Captured"),
        ("FAILED", "Failed"),
        ("CANCELLED", "Cancelled"),
        ("REFUNDED", "Refunded"),
    ]

    booking = models.ForeignKey(
        Booking,
        on_delete=models.CASCADE,
        related_name="payments"
    )

    razorpay_order_id = models.CharField(
        max_length=100,
        unique=True
    )

    razorpay_payment_id = models.CharField(
        max_length=100,
        unique=True,
        null=True,
        blank=True
    )

    razorpay_signature = models.CharField(
        max_length=255,
        null=True,
        blank=True
    )

    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2
    )

    currency = models.CharField(
        max_length=10,
        default="INR"
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="CREATED"
    )

    payment_method = models.CharField(
        max_length=50,
        blank=True,
        null=True
    )

    failure_reason = models.TextField(
        blank=True,
        null=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    def __str__(self):

        return (
            f"{self.booking.booking_reference} - "
            f"{self.razorpay_order_id} - "
            f"{self.status}"
        )


# =========================================================
# BOOKING SEAT
# =========================================================

class BookingSeat(models.Model):

    booking = models.ForeignKey(
        Booking,
        on_delete=models.CASCADE,
        related_name="booking_seats"
    )

    seat = models.OneToOneField(
        Seat,
        on_delete=models.CASCADE,
        related_name="booking_seat"
    )

    def __str__(self):

        return (
            f"{self.booking.booking_reference} - "
            f"{self.seat.seat_number}"
        )


# =========================================================
# REVIEW
# =========================================================

class Review(models.Model):

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="reviews"
    )

    movie = models.ForeignKey(
        Movie,
        on_delete=models.CASCADE,
        related_name="reviews"
    )

    booking = models.ForeignKey(
        Booking,
        on_delete=models.CASCADE,
        related_name="review",
        null=True,
        blank=True
    )

    rating = models.PositiveIntegerField(
        validators=[
            MinValueValidator(1),
            MaxValueValidator(5)
        ]
    )

    comment = models.TextField()

    is_verified_viewer = models.BooleanField(
        default=False
    )

    is_approved = models.BooleanField(
        default=True
    )

    is_reported = models.BooleanField(
        default=False
    )

    report_count = models.PositiveIntegerField(
        default=0
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    class Meta:

        ordering = ["-created_at"]

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "user",
                    "movie"
                ],
                name="one_review_per_user_per_movie"
            )
        ]

    def __str__(self):

        return (
            f"{self.user.username} - "
            f"{self.movie.name} - "
            f"{self.rating}/5"
        )


# =========================================================
# REVIEW REPORT
# =========================================================

class ReviewReport(models.Model):

    REASON_CHOICES = [
        ("spam", "Spam"),
        ("abusive", "Abusive Content"),
        ("inappropriate", "Inappropriate Content"),
        ("fake", "Fake Review"),
        ("other", "Other"),
    ]

    review = models.ForeignKey(
        Review,
        on_delete=models.CASCADE,
        related_name="reports"
    )

    reported_by = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="review_reports"
    )

    reason = models.CharField(
        max_length=50,
        choices=REASON_CHOICES
    )

    description = models.TextField(
        blank=True,
        null=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    class Meta:

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "review",
                    "reported_by"
                ],
                name="one_report_per_user"
            )
        ]

    def __str__(self):

        return (
            f"Report by "
            f"{self.reported_by.username} "
            f"on review {self.review.id}"
        )


# =========================================================
# RECENTLY VIEWED MOVIE
# =========================================================

class RecentlyViewedMovie(models.Model):

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="recently_viewed_movies"
    )

    movie = models.ForeignKey(
        Movie,
        on_delete=models.CASCADE,
        related_name="recent_views"
    )

    viewed_at = models.DateTimeField(
        auto_now=True
    )

    class Meta:

        ordering = ["-viewed_at"]

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "user",
                    "movie"
                ],
                name="unique_recent_movie_per_user"
            )
        ]

    def __str__(self):

        return (
            f"{self.user.username} viewed "
            f"{self.movie.name}"
        )