"""Feed image bytes validated against Meta IG User Media / Image Specifications.

https://developers.facebook.com/documentation/instagram-platform/instagram-graph-api/reference/ig-user/media
JPEG only, <=8 MB, aspect 4:5..1.91:1, width 320..1440, sRGB.
Use a conservative decimal 8 MB bound; never transform bytes after approval.
"""
from settings import ACCOUNT_ID, APP_ID, PARENT_APP_ID, OWNER_ID, USERNAME, BOT_USERNAME, PROFILE, DATA_DIR, PUBLIC_URL, GRAPH_VERSION
import io
from PIL import Image, ImageCms, ImageOps

MAX_BYTES = 8_000_000
SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB')).tobytes()


def _aspect(width, height):
    if width * 5 < height * 4 or width * 100 > height * 191:
        raise ValueError('Feed image aspect must be 4:5 through 1.91:1; no automatic cropping')


def validate_jpeg(raw):
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_BYTES:
        raise ValueError('JPEG must be nonempty and at most 8 MB')
    try:
        with Image.open(io.BytesIO(raw)) as image:
            if image.format != 'JPEG' or image.mode != 'RGB' or getattr(image,'n_frames',1) != 1:
                raise ValueError('Expected a real single RGB JPEG, not renamed or extended media')
            width, height = image.size
            _aspect(width,height)
            if not 320 <= width <= 1440:
                raise ValueError('JPEG width must be 320 through 1440')
            if image.getexif().get(274,1) != 1:
                raise ValueError('JPEG orientation must be normalized before approval')
            profile = image.info.get('icc_profile')
            if profile:
                name = ImageCms.getProfileDescription(ImageCms.ImageCmsProfile(io.BytesIO(profile)))
                if 'srgb' not in name.lower():
                    raise ValueError('JPEG color profile must be sRGB')
            image.verify()
        # verify checks the container; load also rejects truncated JPEG data.
        with Image.open(io.BytesIO(raw)) as decoded:
            decoded.load()
    except (OSError, SyntaxError, TypeError) as exc:
        raise ValueError('Invalid JPEG content') from exc
    return dict(mime='image/jpeg', extension='.jpg', width=width, height=height,
                bytes=len(raw), color_space='sRGB')


def normalize_for_instagram(source):
    if not isinstance(source,bytes) or not source or len(source) > 20*1024*1024:
        raise ValueError('Invalid source image')
    try:
        validate_jpeg(source)
        return source  # Already valid: preserve these exact bytes.
    except ValueError:
        pass
    try:
        with Image.open(io.BytesIO(source)) as original:
            if original.format not in ('PNG','JPEG') or getattr(original,'n_frames',1) != 1:
                raise ValueError('Only static PNG/JPEG source artifacts supported')
            image = ImageOps.exif_transpose(original)
            image.load()
            _aspect(*image.size)
            profile = original.info.get('icc_profile')
            if image.mode in ('RGBA','LA') or 'transparency' in image.info:
                alpha = image.convert('RGBA')
                background = Image.new('RGBA',alpha.size,'white')
                image = Image.alpha_composite(background,alpha).convert('RGB')
            else:
                image = image.convert('RGB')
            if profile:
                image = ImageCms.profileToProfile(image,ImageCms.ImageCmsProfile(io.BytesIO(profile)),
                                                 ImageCms.ImageCmsProfile(io.BytesIO(SRGB)),outputMode='RGB')
            width, height = image.size
            target = max(320,min(1440,width))
            if target != width:
                image = image.resize((target,round(height*target/width)),Image.Resampling.LANCZOS)
            for quality in (95,90,85,80):
                out = io.BytesIO()
                image.save(out,'JPEG',quality=quality,subsampling=0,icc_profile=SRGB,optimize=True)
                result = out.getvalue()
                if len(result) <= MAX_BYTES:
                    validate_jpeg(result)
                    return result
    except (OSError, SyntaxError, TypeError, ImageCms.PyCMSError) as exc:
        raise ValueError('Cannot normalize source image') from exc
    raise ValueError('Normalized JPEG exceeds 8 MB')
