
from django.contrib import admin
from django import forms
from .signals import update_movie_rating
from django.db import transaction
from django.urls import path
from django.shortcuts import render, redirect
from django.contrib import messages

from .models import (
    Genre,
    Language,
    CastMember,
    Movie,
    MoviePoster,
    Theater,
    Seat,
    Booking,
    BookingSeat,
    Payment,
    Review,
    ReviewReport,
    RecentlyViewedMovie,
)


# =========================================================
# GENRE ADMIN
# =========================================================

@admin.register(Genre)
class GenreAdmin(admin.ModelAdmin):

    list_display = (
        "id",
        "name",
    )

    search_fields = (
        "name",
    )

    ordering = (
        "name",
    )


# =========================================================
# LANGUAGE ADMIN
# =========================================================

@admin.register(Language)
class LanguageAdmin(admin.ModelAdmin):

    list_display = (
        "id",
        "name",
    )

    search_fields = (
        "name",
    )

    ordering = (
        "name",
    )


# =========================================================
# CAST MEMBER ADMIN
# =========================================================

@admin.register(CastMember)
class CastMemberAdmin(admin.ModelAdmin):

    list_display = (
        "id",
        "name",
        "role",
        "photo",
    )

    search_fields = (
        "name",
        "role",
    )

    list_filter = (
        "role",
    )


# =========================================================
# MOVIE POSTER INLINE
# =========================================================

class MoviePosterInline(admin.TabularInline):

    model = MoviePoster

    extra = 1

    fields = (
        "image",
        "uploaded_at",
    )

    readonly_fields = (
        "uploaded_at",
    )


# =========================================================
# MOVIE ADMIN
# =========================================================

@admin.register(Movie)
class MovieAdmin(admin.ModelAdmin):

    list_display = (
        "name",
        "display_genres",
        "display_languages",
        "age_certification",
        "duration",
        "release_date",
        "rating",
        "popularity",
    )

    search_fields = (
        "name",
        "description",
        "genre__name",
        "language__name",
        "cast__name",
    )

    list_filter = (
        "genre",
        "language",
        "age_certification",
        "release_date",
    )

    filter_horizontal = (
        "genre",
        "language",
        "cast",
    )

    readonly_fields = (
    "rating",
    "created_at",
    "updated_at",
)

    inlines = [
        MoviePosterInline,
    ]

    fieldsets = (

        (
            "Movie Information",
            {
                "fields": (
                    "name",
                    "image",
                    "description",
                )
            }
        ),

        (
            "Movie Classification",
            {
                "fields": (
                    "genre",
                    "language",
                    "cast",
                    "age_certification",
                )
            }
        ),

        (
            "Trailer",
            {
                "fields": (
                    "trailer_url",
                ),
                "description": (
                    "Enter a YouTube trailer URL."
                ),
            }
        ),

        (
            "Movie Details",
            {
                "fields": (
                    "duration",
                    "release_date",
                    "rating",
                    "popularity",
                )
            }
        ),

        (
            "Timestamps",
            {
                "fields": (
                    "created_at",
                    "updated_at",
                )
            }
        ),
    )

    def display_genres(self, obj):

        return ", ".join(
            genre.name
            for genre in obj.genre.all()
        )

    display_genres.short_description = "Genre"

    def display_languages(self, obj):

        return ", ".join(
            language.name
            for language in obj.language.all()
        )

    display_languages.short_description = "Language"


# =========================================================
# MOVIE POSTER ADMIN
# =========================================================

@admin.register(MoviePoster)
class MoviePosterAdmin(admin.ModelAdmin):

    list_display = (
        "id",
        "movie",
        "image",
        "uploaded_at",
    )

    search_fields = (
        "movie__name",
    )

    list_filter = (
        "uploaded_at",
    )

    readonly_fields = (
        "uploaded_at",
    )


# =========================================================
# THEATER ADMIN
# =========================================================

@admin.register(Theater)
class TheaterAdmin(admin.ModelAdmin):

    list_display = (
    "name",
    "screen_name",
    "movie",
    "city",
    "time",
    "ticket_price",
)

    search_fields = (
    "name",
    "screen_name",
    "city",
    "movie__name",
)
    list_filter = (
        "city",
        "movie",
    )

    ordering = (
        "city",
        "name",
        "time",
    )


# =========================================================
# SEAT GENERATION FORM
# =========================================================

class SeatGenerationForm(forms.Form):

    theater = forms.ModelChoiceField(
        queryset=Theater.objects.all(),
        label="Theater"
    )

    number_of_seats = forms.IntegerField(
        min_value=1,
        max_value=500,
        label="Number of Seats",
        help_text=(
            "Example: 32 creates "
            "A1-A8, B1-B8, C1-C8, D1-D8."
        )
    )


# =========================================================
# SEAT ADMIN
# =========================================================

@admin.register(Seat)
class SeatAdmin(admin.ModelAdmin):

    change_list_template = (
        "admin/movies/seat/change_list.html"
    )

    list_display = (
        "seat_number",
        "theater",
        "is_booked",
    )

    list_filter = (
        "theater",
        "is_booked",
    )

    search_fields = (
        "seat_number",
        "theater__name",
    )

    def get_urls(self):

        custom_urls = [

            path(
                "generate-seats/",
                self.admin_site.admin_view(
                    self.generate_seats
                ),
                name="movies_seat_generate_seats",
            ),

        ]

        return custom_urls + super().get_urls()


    def generate_seats(self, request):

        if request.method == "POST":

            form = SeatGenerationForm(request.POST)

            if form.is_valid():

                theater = form.cleaned_data["theater"]
                number_of_seats = form.cleaned_data["number_of_seats"]

                seats_per_row = 8
                created_count = 0

                with transaction.atomic():

                    for seat_number_index in range(number_of_seats):

                        row_index = seat_number_index // seats_per_row
                        seat_index = seat_number_index % seats_per_row

                        row_letter = chr(ord("A") + row_index)

                        seat_number = f"{row_letter}{seat_index + 1}"

                        seat, created = Seat.objects.get_or_create(
                            theater=theater,
                            seat_number=seat_number,
                            defaults={
                                "is_booked": False
                            }
                        )

                        if created:
                            created_count += 1

                if created_count > 0:

                    messages.success(
                        request,
                        f"{created_count} seats created successfully for {theater.name}."
                    )

                else:

                    messages.warning(
                        request,
                        f"All requested seats already exist for {theater.name}."
                    )

                return redirect("admin:movies_seat_changelist")

        else:

            form = SeatGenerationForm()

        context = {
            **self.admin_site.each_context(request),
            "title": "Generate Seats",
            "form": form,
        }

        return render(
            request,
            "admin/movies/seat/generate_seats.html",
            context
        )


# =========================================================
# BOOKING ADMIN
# =========================================================

@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):

    list_display = (
        "id",
        "booking_reference",
        "user",
        "movie",
        "theater",
        "payment_reference",
        "watched",
        "booked_at",
    )

    search_fields = (
        "booking_reference",
        "payment_reference",
        "user__username",
        "movie__name",
    )

    list_filter = (
        "movie",
        "theater",
        "watched",
        "booked_at",
    )

    readonly_fields = (
        "booking_reference",
        "booked_at",
        "ticket_pdf",
    )


# =========================================================
# BOOKING SEAT ADMIN
# =========================================================

@admin.register(BookingSeat)
class BookingSeatAdmin(admin.ModelAdmin):

    list_display = (
        "booking",
        "seat",
    )

    search_fields = (
        "booking__booking_reference",
        "seat__seat_number",
    )





# =========================================================
# REVIEW ADMIN
# =========================================================

@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):

    list_display = (
        "id",
        "user",
        "movie",
        "rating",
        "is_verified_viewer",
        "is_approved",
        "is_reported",
        "report_count",
        "created_at",
    )

    search_fields = (
        "user__username",
        "movie__name",
        "comment",
    )

    list_filter = (
        "rating",
        "is_verified_viewer",
        "is_approved",
        "is_reported",
        "created_at",
    )

    readonly_fields = (
        "created_at",
        "updated_at",
    )

    actions = [
        "approve_selected_reviews",
        "reject_selected_reviews",
    ]

    @admin.action(description="Approve selected reviews")
    def approve_selected_reviews(self, request, queryset):

        movie_ids = set(
            queryset.values_list("movie_id", flat=True)
        )

        queryset.update(is_approved=True)

        for movie_id in movie_ids:
            update_movie_rating(movie_id)

        self.message_user(
            request,
            "Selected reviews approved and movie ratings updated."
        )

    @admin.action(description="Reject selected reviews")
    def reject_selected_reviews(self, request, queryset):

        movie_ids = set(
            queryset.values_list("movie_id", flat=True)
        )

        queryset.update(is_approved=False)

        for movie_id in movie_ids:
            update_movie_rating(movie_id)

        self.message_user(
            request,
            "Selected reviews rejected and movie ratings updated."
        )



# =========================================================
# REVIEW REPORT ADMIN
# =========================================================

@admin.register(ReviewReport)
class ReviewReportAdmin(admin.ModelAdmin):

    list_display = (
        "id",
        "review",
        "reported_by",
        "reason",
        "created_at",
    )

    search_fields = (
        "review__movie__name",
        "review__user__username",
        "reported_by__username",
        "description",
    )

    list_filter = (
        "reason",
        "created_at",
    )

    readonly_fields = (
        "created_at",
    )


# =========================================================
# RECENTLY VIEWED MOVIE ADMIN
# =========================================================

@admin.register(RecentlyViewedMovie)
class RecentlyViewedMovieAdmin(admin.ModelAdmin):

    list_display = (
        "id",
        "user",
        "movie",
        "viewed_at",
    )

    search_fields = (
        "user__username",
        "movie__name",
    )

    list_filter = (
        "viewed_at",
    )

    readonly_fields = (
        "viewed_at",
    )

# =========================================================
# PAYMENT ADMIN
# =========================================================

@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):

    list_display = (
        "id",
        "booking",
        "amount",
        "currency",
        "status",
        "created_at",
        "updated_at",
    )

    search_fields = (
        "booking__booking_reference",
        "razorpay_order_id",
        "razorpay_payment_id",
        "razorpay_refund_id",
    )

    list_filter = (
        "status",
        "currency",
        "created_at",
    )

    readonly_fields = (
        "booking",
        "amount",
        "currency",
        "status",
        "razorpay_order_id",
        "razorpay_payment_id",
        "razorpay_refund_id",
        "created_at",
        "updated_at",
    )

    ordering = (
        "-created_at",
    )
