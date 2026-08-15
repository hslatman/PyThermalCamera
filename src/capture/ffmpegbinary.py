import os
import shutil
from typing import Callable

from src.capture.errors import FfmpegNotFoundError

FFMPEG_MISSING_MESSAGE = (
    "No usable ffmpeg binary was found. Install one with 'pip install imageio-ffmpeg' "
    "(recommended, no system packages needed), or 'brew install ffmpeg', "
    "or point at an existing binary with --ffmpeg-path."
)

def _resolveFromImageio() -> str:
    """
    Returns the path to the ffmpeg binary bundled with imageio-ffmpeg.
    Raises ImportError if the package is not installed.
    """
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()

def resolveFfmpegPath(
        override: str | None = None,
        whichFn: Callable[[str], str | None] = shutil.which,
        imageioResolver: Callable[[], str] = _resolveFromImageio) -> str:
    """
    Resolves which ffmpeg binary to use, in priority order:

      1. An explicit --ffmpeg-path override.
      2. The binary bundled with imageio-ffmpeg, which requires no system packages.
      3. An ffmpeg on PATH.

    The resolver functions are injectable so this can be tested without touching the filesystem.
    """
    if override is not None:
        if not os.path.isfile(override):
            raise FfmpegNotFoundError(f"The ffmpeg path provided does not exist: {override}")
        return override

    try:
        bundled = imageioResolver()
        if bundled:
            return bundled
    except Exception:
        # imageio-ffmpeg is optional; fall through to PATH.
        pass

    fromPath = whichFn("ffmpeg")
    if fromPath:
        return fromPath

    raise FfmpegNotFoundError(FFMPEG_MISSING_MESSAGE)
