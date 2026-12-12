from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
import debug_toolbar

urlpatterns = [

    # Admin
    path(
        'admin/',
        admin.site.urls
    ),

    # Users
    path(
        'users/',
        include('users.urls')
    ),

    # Login / Signup / User pages
    path(
        '',
        include('users.urls')
    ),

    # Movies / Theaters / Seats / Booking / Ticket
    path(
        'movies/',
        include('movies.urls')
    ),
]


# Serve media files during development
if settings.DEBUG:
    urlpatterns += static(
        settings.MEDIA_URL,
        document_root=settings.MEDIA_ROOT
    )
