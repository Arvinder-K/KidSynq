import os
import uuid
from pathlib import Path
from django.conf import settings


ALLOWED_IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.svg'}
STOCK_AVATAR_PREFIX = '/static/images/avatars/'


def save_profile_photo(request, obj):
    """Save an uploaded profile image or selected stock avatar onto `obj.photo`."""
    uploaded = request.FILES.get('photo_file')
    if uploaded:
        ext = Path(uploaded.name).suffix.lower()
        if ext not in ALLOWED_IMAGE_EXTS:
            return False, "Unsupported image format. Please choose PNG, JPG, WEBP, GIF, or SVG."

        dest_dir = Path(settings.MEDIA_ROOT) / 'profile_photos'
        os.makedirs(dest_dir, exist_ok=True)
        filename = f"{obj.__class__.__name__.lower()}_{obj.pk}_{uuid.uuid4().hex[:8]}{ext}"
        dest_path = dest_dir / filename

        with open(dest_path, 'wb+') as f:
            for chunk in uploaded.chunks():
                f.write(chunk)

        obj.photo = f"{settings.MEDIA_URL}profile_photos/{filename}"
        obj.save(update_fields=['photo', 'updated_at'])
        return True, "Profile picture uploaded successfully."

    stock_path = request.POST.get('stock_photo', '').strip()
    if stock_path.startswith(STOCK_AVATAR_PREFIX) and '..' not in stock_path:
        obj.photo = stock_path
        obj.save(update_fields=['photo', 'updated_at'])
        return True, "Stock profile picture updated."

    return False, "Please select an image file or stock avatar first."
