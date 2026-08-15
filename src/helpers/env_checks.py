import io
import sys

def is_raspberrypi():
    """
    Checks if we're running on a Raspberry Pi by reading the device model from the system's device tree.
    Taken from the original repo from Les Wright.
    """
    try:
        with io.open('/sys/firmware/devicetree/base/model', 'r') as m:
            if 'raspberry pi' in m.read().lower(): return True
    except Exception: pass # TODO: catch specific exceptions?
    return False

def isMacPlatform(platform: str = sys.platform) -> bool:
    """
    Checks if we're running on macOS.
    """
    return platform.startswith("darwin")

def isWindowsPlatform(platform: str = sys.platform) -> bool:
    """
    Checks if we're running on Windows.
    """
    return platform.startswith("win")

def isLinuxPlatform(platform: str = sys.platform) -> bool:
    """
    Checks if we're running on Linux (including Raspberry Pi OS).
    """
    return platform.startswith("linux")