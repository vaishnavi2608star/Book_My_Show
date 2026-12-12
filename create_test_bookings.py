
import os

# Configure Django settings
os.environ.setdefault(
    "DJANGO_SETTINGS_MODULE",
    "bookmySeat.settings"
)

# Select the performance test database
os.environ["PERFORMANCE_TEST"] = "True"

import django
django.setup()
from django.conf import settings
from django.db import transaction
from movies.models import Booking, Theater
from django.contrib.auth import get_user_model

# Safety check
db_path = str(settings.DATABASES["default"]["NAME"])
print("Database:", db_path)

if not db_path.endswith("db_performance_test.sqlite3"):
    raise Exception("Wrong database! Stopping.")

User = get_user_model()

users = list(User.objects.order_by("id"))
theaters = list(Theater.objects.select_related("movie").order_by("id"))

if not users or not theaters:
    raise Exception("Users or theaters are missing.")

statuses = ["CONFIRMED", "CANCELLED", "FAILED", "EXPIRED", "PENDING"]

total_records = 100000
batch_size = 2000
created = 0

for start in range(0, total_records, batch_size):
    batch = []

    for i in range(start, min(start + batch_size, total_records)):
        theater = theaters[i % len(theaters)]

        booking = Booking(
            user=users[i % len(users)],
            movie=theater.movie,
            theater=theater,
            booking_reference=f"PERFTEST-{i + 1:06d}",
            status=statuses[i % len(statuses)],
            watched=False,
        )

        batch.append(booking)

    with transaction.atomic():
        Booking.objects.bulk_create(batch, batch_size=batch_size)

    created += len(batch)

    if created % 10000 == 0:
        print(f"Created {created} bookings")

print("Finished!")
print("Test bookings created:", created)
print("Total bookings:", Booking.objects.count())
