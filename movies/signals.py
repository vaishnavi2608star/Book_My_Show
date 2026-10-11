
from django.db.models import Avg
from django.db.models.signals import post_save, post_delete
from django.dispatch import receiver

from .models import Review, Movie


def update_movie_rating(movie_id):
    average = (
        Review.objects
        .filter(
            movie_id=movie_id,
            is_approved=True,
        )
        .aggregate(
            avg=Avg("rating")
        )["avg"]
    )

    if average is None:
        value = 0.0
    else:
        value = round(float(average), 1)

    Movie.objects.filter(
        id=movie_id
    ).update(
        rating=value
    )


@receiver(post_save, sender=Review)
def review_saved(sender, instance, **kwargs):
    update_movie_rating(
        instance.movie_id
    )


@receiver(post_delete, sender=Review)
def review_deleted(sender, instance, **kwargs):
    update_movie_rating(
        instance.movie_id
    )

