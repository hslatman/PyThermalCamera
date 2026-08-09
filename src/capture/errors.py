class CaptureError(RuntimeError):
    """
    Base class for all capture failures.
    Subclasses RuntimeError so existing callers that catch RuntimeError keep working.
    """

class FfmpegNotFoundError(CaptureError):
    """
    Raised when no usable ffmpeg binary could be resolved.
    """

class CameraAccessDeniedError(CaptureError):
    """
    Raised when the operating system denied access to the camera.
    """

class CaptureStartupError(CaptureError):
    """
    Raised when a capture backend opened but never produced a usable frame.
    """
