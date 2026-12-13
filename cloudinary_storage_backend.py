
from cloudinary_storage.storage import MediaCloudinaryStorage
from django.conf import settings


class CustomCloudinaryStorage(MediaCloudinaryStorage):

    def url(self, name):
        if not name:
            return ""

        prefix = settings.MEDIA_URL.strip("/")
        name = name.lstrip("/")

        if prefix and not name.startswith(prefix + "/"):
            name = f"{prefix}/{name}"

        cloud_name = settings.CLOUDINARY_STORAGE["CLOUD_NAME"]

        # Add .jpg only if the filename does not already have it
        if not name.lower().endswith(".jpg"):
            name = f"{name}.jpg"

        return (
            f"https://res.cloudinary.com/{cloud_name}"
            f"/image/upload/{name}"
        )
