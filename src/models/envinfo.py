from dataclasses import dataclass, field

from src.helpers.env_checks import is_raspberrypi, isLinuxPlatform, isMacPlatform, isWindowsPlatform

@dataclass
class EnvInfo:
    """
    A dataclass to hold information about the environment the program is running in.
    This can be used to adjust behavior based on the environment, such as if we're running on a Raspberry Pi or not.
    """
    isPi: bool = field(default_factory=is_raspberrypi)
    isMac: bool = field(default_factory=isMacPlatform)
    isWindows: bool = field(default_factory=isWindowsPlatform)
    isLinux: bool = field(default_factory=isLinuxPlatform)
