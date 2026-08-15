import logging

from src.capture.ffmpegbinary import resolveFfmpegPath
from src.capture.ffmpegsource import FfmpegFrameSource
from src.capture.framesource import FrameSource
from src.capture.opencvsource import OpenCvFrameSource
from src.models.deviceinfo import DeviceInfo
from src.models.envinfo import EnvInfo

def createFrameSource(
        deviceInfo: DeviceInfo,
        deviceIndex: int,
        environment: EnvInfo,
        logger: logging.Logger,
        ffmpegPath: str | None = None) -> FrameSource:
    """
    Builds the right capture backend for the current platform.

    macOS uses ffmpeg against an AVFoundation input because OpenCV's AVFoundation backend
    always converts frames to BGR, which destroys the thermal data. Windows and Linux keep
    using OpenCV directly.
    """
    if environment.isMac:
        resolvedPath = resolveFfmpegPath(override=ffmpegPath)
        logger.info(f"Using the ffmpeg capture backend on macOS with binary: {resolvedPath}")
        return FfmpegFrameSource(
            deviceInfo=deviceInfo,
            deviceIndex=deviceIndex,
            logger=logger.getChild("FfmpegFrameSource"),
            ffmpegPath=resolvedPath)

    logger.info("Using the OpenCV capture backend.")
    return OpenCvFrameSource(
        deviceInfo=deviceInfo,
        deviceIndex=deviceIndex,
        environment=environment,
        logger=logger.getChild("OpenCvFrameSource"))
