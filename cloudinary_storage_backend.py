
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

        return (
            f"https://res.cloudinary.com/{cloud_name}"
            f"/image/upload/{name}.jpg"
        )
