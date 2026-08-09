import logging

import cv2, time, os, sys, numpy as np
from numpy.typing import NDArray
from src.capture.factory import createFrameSource
from src.capture.framelayout import splitFrameData
from src.enums.ThermalByteOrderEnum import ThermalByteOrder
from src.defaults.values import *
from src.defaults.keybinds import *
from src.enums.ColormapEnum import Colormap
from src.controllers.guiController import GuiController
from src.enums.TemperatureUnitEnum import TemperatureUnit, getSymbolFromTempUnit
from src.helpers.conversions import convertTemperatureDeltaForDisplay, convertTemperatureForDisplay
from src.helpers.rotation import cycleQuarterTurns, rotateFrameData
from src.models.deviceinfo import DeviceInfo
from src.models.envinfo import EnvInfo

class ThermalCameraController:
    def __init__(self, 
                 device: DeviceInfo,
                 logger: logging.Logger,
                 device_index: int = DEFAULT_VIDEO_DEVICE_INDEX,
                 environment: EnvInfo = EnvInfo(),
                 mediaOutputPath: str = DEFAULT_MEDIA_OUTPUT_PATH,
                 temperatureUnit: TemperatureUnit = TemperatureUnit.CELSIUS,
                 ffmpegPath: str | None = None,
                 rotationQuarterTurns: int = DEFAULT_ROTATION_QUARTER_TURNS):
        self.logger = logger
        self.logger.info(f"Initializing ThermalCameraController for device '{device.name}' at index {device_index}")
        
        # Parameters init
        self._deviceInfo: DeviceInfo = device
        self._deviceIndex: int = device_index
        self._env: EnvInfo = environment
        self._temperatureUnit: TemperatureUnit = temperatureUnit
        self._temperatureUnitSymbol: str = getSymbolFromTempUnit(self._temperatureUnit)

        # Log if rpi is detected
        if self._env.isPi:
            self.logger.info("Detected Raspberry Pi environment.")

        # Calculated values init
        self._rawTemp = DEFAULT_TEMPERATURE_RAW
        self._temp = DEFAULT_TEMPERATURE
        self._maxTemp = DEFAULT_TEMPERATURE_MAX
        self._minTemp = DEFAULT_TEMPERATURE_MIN
        self._avgTemp = DEFAULT_TEMPERATURE_AVG
        self._mcol: int = 0
        self._mrow: int = 0
        self._lcol: int = 0
        self._lrow: int = 0
        
        # Media/recording init
        self._isRecording = DEFAULT_RECORDING_STATE
        self._mediaOutputPath: str = mediaOutputPath
        
        if not os.path.exists(self._mediaOutputPath):
            self.logger.info(f"Media output path '{self._mediaOutputPath}' does not exist. Creating directory.")
            os.makedirs(self._mediaOutputPath)
        
        # GUI Init
        self._guiController = GuiController(
            logger=logger.getChild("GuiController")
            , width=self._deviceInfo.specs.imaging.ir_resolution_width_px
            , height=self._deviceInfo.specs.imaging.ir_resolution_height_px
            , temperatureUnit=self._temperatureUnit
            , reverseOutput=self._deviceInfo.misc.reverse_output
            , rotationQuarterTurns=rotationQuarterTurns)
        
        # Capture init
        self._ffmpegPath = ffmpegPath
        self._frameSource = None
        self._videoOut = None
        self._didLogFrameLayoutWarning = False
        self._frameLayoutWarningState: dict = {}
        self._didLogThermalByteOrder = False

        self.logger.info("ThermalCameraController initialized successfully")
        self.logger.debug(f"Device Info: {self._deviceInfo}")

    def _rawFromBytes(self, byte0: int, byte1: int) -> int:
        """
        Combine two uint8 bytes into a 16-bit raw temperature sample.

        The original TC001 script treats channel 0 as the LSB and channel 1 as the MSB.
        Some Windows capture paths/backends can swap this ordering, so we allow autodetection.
        """
        self.logger.debug(f"Combining bytes into raw temperature with byte0={byte0}, byte1={byte1}, thermal_byte_order={self._deviceInfo.misc.thermal_byte_order}")
        if self._deviceInfo.misc.thermal_byte_order == ThermalByteOrder.LSB_BYTE_1:
            return int(byte1) + (int(byte0) << 8)
        return int(byte0) + (int(byte1) << 8)
    
    def is_plausible_celsius(self, temp: float) -> bool:
        """
        Checks if a temperature is within a plausible range for Celsius temperatures that the device should be able to read.
        Used primarily for autodetecting byte order and errors in data.
        """
        isPlausible = self._deviceInfo.specs.functions.measurement_range_min_c <= temp <= self._deviceInfo.specs.functions.measurement_range_max_c
        if not isPlausible and not self._didLogThermalByteOrder:
            self.logger.warning(
                f"Temperature {temp}°C is outside plausible range for device '{self._deviceInfo.name}' "
                f"({self._deviceInfo.specs.functions.measurement_range_min_c}°C to {self._deviceInfo.specs.functions.measurement_range_max_c}°C). "
                "This may indicate an incorrect thermal byte order or an issue with the data. "
                "If you are seeing incorrect temperatures, try changing the byte order setting for this device."
            )
            self._didLogThermalByteOrder = True
        return isPlausible

    @staticmethod
    def printBindings():
        """
        Print key bindings for the program.
        """
        print('Key Bindings:\n')
        print(f'{KEY_INCREASE_BLUR} {KEY_DECREASE_BLUR}: Increase/Decrease Blur')
        print(f'{KEY_INCREASE_FLOATING_HIGH_LOW_TEMP_LABEL_THRESHOLD} {KEY_DECREASE_FLOATING_HIGH_LOW_TEMP_LABEL_THRESHOLD}: Floating High and Low Temp Label Threshold')
        print(f'{KEY_INCREASE_SCALE} {KEY_DECREASE_SCALE}: Change Interpolated scale Note: This will not change the window size on the Pi')
        print(f'{KEY_INCREASE_CONTRAST} {KEY_DECREASE_CONTRAST}: Contrast')
        print(f'{KEY_FULLSCREEN} {KEY_WINDOWED}: Fullscreen Windowed (note going back to windowed does not seem to work on the Pi!)')
        print(f'{KEY_RECORD} {KEY_STOP}: Record and Stop')
        print(f'{KEY_SNAPSHOT} : Snapshot')
        print(f'{KEY_CYCLE_THROUGH_COLORMAPS} : Cycle through ColorMaps')
        print(f'{KEY_INVERT} : Invert ColorMap')
        print(f'{KEY_TOGGLE_HUD} : Toggle HUD')
        print(f'{KEY_TOGGLE_TEMP_UNIT} : Toggle Celsius/Fahrenheit')
        print(f'{KEY_TOGGLE_OUTPUT_MODE} : Swap Frame Halves (fixes wrong half displaying)')
        print(f'{KEY_TOGGLE_PIP} : Toggle Picture-in-Picture Window')
        print(f'{KEY_ROTATE} : Rotate the view 90 degrees clockwise (cannot change while recording)')
        print(f'{KEY_QUIT} : Quit')

    @staticmethod
    def printCredits():
        """
        Print credits/author(s) for the program.
        """
        print('Original Author: Les Wright 21 June 2023')
        print('https://youtube.com/leslaboratory')
        print('Fork Author: Riley Meyerkorth 17 January 2025')
        print('A Python program to read, parse and display thermal data from the Topdon TC001 and TS001 Thermal cameras!\n')
    
    def _checkForKeyPress(self, keyPress: int, img):
        """
        Checks and acts on key presses. Calls upon the GUI controller to handle GUI-related key presses, and handles recording and snapshot key presses itself since they involve media controls in addition to GUI changes.
        TODO/CONSIDER: move recording controls and ALL keypresses to gui controller?
        """
        self._guiController.handleKeyPresses(keyPress, self._deviceInfo)

        ### Temp Units
        if keyPress == ord(KEY_TOGGLE_TEMP_UNIT): # Toggle temperature unit
            if self._temperatureUnit == TemperatureUnit.CELSIUS:
                self._temperatureUnit = TemperatureUnit.FAHRENHEIT
            elif self._temperatureUnit == TemperatureUnit.FAHRENHEIT:
                self._temperatureUnit = TemperatureUnit.KELVIN
            else:
                self._temperatureUnit = TemperatureUnit.CELSIUS

            self._temperatureUnitSymbol = getSymbolFromTempUnit(self._temperatureUnit)
            self.logger.info("Temperature unit changed to %s", self._temperatureUnit.name)
            self._guiController.temperatureUnitSymbol = self._temperatureUnitSymbol
        
        ### RECORDING/MEDIA CONTROLS
        if keyPress == ord(KEY_RECORD) and not self._isRecording: # Start recording
            self._videoOut = self._record()
            self._isRecording = True
            self._guiController.recordingStartTime = time.time()

        if keyPress == ord(KEY_STOP) and self._isRecording: # Stop recording
            self._isRecording = False
            # Release the writer here rather than only on quit, otherwise the AVI is not
            # finalized until the program exits and a stopped recording stays unplayable.
            if self._videoOut is not None:
                self._videoOut.release()
                self._videoOut = None
            self.logger.info("Stopped recording.")
            self._guiController.recordingDuration = DEFAULT_RECORDING_DURATION

        ### ORIENTATION
        if keyPress == ord(KEY_ROTATE): # Rotate the view a quarter turn clockwise
            if self._isRecording:
                # A VideoWriter is fixed to the frame size it was opened with, and a quarter
                # turn swaps width and height, so frames would be silently dropped mid-file.
                self.logger.warning("Ignoring rotation while recording; stop the recording first.")
            else:
                self._guiController.rotationQuarterTurns = cycleQuarterTurns(
                    self._guiController.rotationQuarterTurns)
                self._guiController.resizeWindowToOutput()
                self.logger.info(
                    "Rotation changed to %d degrees.",
                    self._guiController.rotationQuarterTurns * 90)

        if keyPress == ord(KEY_SNAPSHOT): # Take a snapshot
            self._guiController.last_snapshot_time = self._snapshot(img)

    def _record(self):
        """
        Start recording video to file.
        """
        self.logger.info("Starting recording...")

        currentTimeStr = time.strftime("%Y%m%d--%H%M%S")
        #do NOT use mp4 here, it is flakey!
        self._videoOut = cv2.VideoWriter(
            f"{self._mediaOutputPath}/{currentTimeStr}-output.avi",
            cv2.VideoWriter_fourcc(*'YUY2'),
            self._deviceInfo.specs.imaging.frame_rate_hz,
            (self._guiController.outputWidth, self._guiController.outputHeight))
        return self._videoOut
    
    def _snapshot(self, img):
        """
        Takes a snapshot of the current frame.
        """
        self.logger.info("Taking snapshot...")
        #I would put colons in here, but it Win throws a fit if you try and open them!
        currentTimeStr = time.strftime("%Y%m%d-%H%M%S") 
        self._guiController.last_snapshot_time = time.strftime("%H:%M:%S")
        if not cv2.imwrite(f"{self._mediaOutputPath}/{self._deviceInfo.name}-{currentTimeStr}.png", img):
            self.logger.error("Failed to save snapshot.")
        else:
            self.logger.info(f"Snapshot saved to {self._mediaOutputPath}/{self._deviceInfo.name}-{currentTimeStr}.png")
        return self._guiController.last_snapshot_time

    def normalizeTemperature(self, rawTemp: float, d: int = DEFAULT_NORMALIZATION_DIVISOR, c: float = DEFAULT_NORMALIZATION_OFFSET) -> float:
        """
        Normalizes/converts the raw temperature data using the formula found by LeoDJ.
        Link: https://www.eevblog.com/forum/thermal-imaging/infiray-and-their-p2-pro-discussion/200/
        """
        self.logger.debug(f"Normalizing temperature with rawTemp={rawTemp}, rawTemp/d={rawTemp/d}, d={d}, c={c}")
        return (rawTemp/d) - c

    def calculateTemperature(self, thdata: NDArray) -> float:
        """
        Calculates the (normalized) temperature of the frame.
        """
        raw = self.calculateRawTemperature(thdata)
        return round(self.normalizeTemperature(raw, d=self._deviceInfo.misc.normalization_divisor, c=self._deviceInfo.misc.normalization_offset), DEFAULT_TEMPERATURE_SIG_DIGITS)

    def calculateRawTemperature(self, thdata: NDArray) -> float:
        """
        Calculates the raw temperature of the center of the frame.
        """
        self.logger.debug(f"Calculating raw temperature from thermal data with shape {thdata.shape} and dtype {thdata.dtype}")
        if thdata.size == 0 or thdata.shape[0] == 0 or thdata.shape[1] == 0:
            self.logger.warning("Thermal data is empty or has invalid shape. Returning default raw temperature.")
            return DEFAULT_TEMPERATURE_RAW

        centerRow = thdata.shape[0] // 2
        centerCol = thdata.shape[1] // 2
        b0 = int(thdata[centerRow, centerCol, 0])
        b1 = int(thdata[centerRow, centerCol, 1])
        return self._rawFromBytes(b0, b1)

    def calculateAverageTemperature(self, thdata: NDArray) -> float:
        """
        Calculates the average temperature of the frame.
        """
        self.logger.debug(f"Calculating average temperature from thermal data with shape {thdata.shape} and dtype {thdata.dtype}")
        if thdata is None or thdata.size == 0 or thdata.ndim < 3 or thdata.shape[2] < 2:
            self.logger.warning("Thermal data is empty or has invalid shape. Returning default average temperature.")
            return DEFAULT_TEMPERATURE_AVG

        b0avg = int(thdata[..., 0].mean())
        b1avg = int(thdata[..., 1].mean())
        raw = self._rawFromBytes(b0avg, b1avg)
        return round(self.normalizeTemperature(raw, d=self._deviceInfo.misc.normalization_divisor, c=self._deviceInfo.misc.normalization_offset), DEFAULT_TEMPERATURE_SIG_DIGITS)

    def calculateMinimumTemperature(self, thdata: NDArray) -> float:
        """
        Calculates the minimum temperature of the frame.
        """
        self.logger.debug(f"Calculating minimum temperature from thermal data with shape {thdata.shape} and dtype {thdata.dtype}")

        # Find the min temperature in the frame
        posmin = int(thdata[...,1].argmin())
        
        # Since argmax returns a linear index, convert back to row and col
        width = thdata.shape[1]
        self._lcol, self._lrow = divmod(posmin, width)
        b0 = int(thdata[self._lcol, self._lrow, 0])
        b1 = int(thdata[self._lcol, self._lrow, 1])
        raw = self._rawFromBytes(b0, b1)

        return round(self.normalizeTemperature(raw, d=self._deviceInfo.misc.normalization_divisor, c=self._deviceInfo.misc.normalization_offset), DEFAULT_TEMPERATURE_SIG_DIGITS)

    def calculateMaximumTemperature(self, thdata: NDArray) -> float:
        """
        Calculates the maximum temperature of the frame.
        """
        self.logger.debug(f"Calculating maximum temperature from thermal data with shape {thdata.shape} and dtype {thdata.dtype}")

        # Find the max temperature in the frame
        lomax = int(thdata[...,1].max())
        posmax = int(thdata[...,1].argmax())

        # Since argmax returns a linear index, convert back to row and col
        width = thdata.shape[1]
        self._mcol, self._mrow = divmod(posmax, width)
        b0 = int(thdata[self._mcol, self._mrow, 0])
        b1 = int(thdata[self._mcol, self._mrow, 1])
        raw = self._rawFromBytes(b0, b1)

        return round(self.normalizeTemperature(raw, d=self._deviceInfo.misc.normalization_divisor, c=self._deviceInfo.misc.normalization_offset), DEFAULT_TEMPERATURE_SIG_DIGITS)

    def _splitFrameData(self, frame: NDArray, *, logWarnings: bool = True) -> tuple[NDArray | None, NDArray | None]:
        """
        Splits frame into visible-image and thermal-data halves, handling backend-specific layouts.
        """
        imdata, thdata = splitFrameData(
            frame,
            self._deviceInfo,
            self.logger,
            logWarnings=logWarnings,
            warningState=self._frameLayoutWarningState)
        self._didLogFrameLayoutWarning = bool(
            self._frameLayoutWarningState.get("didLogFrameLayoutWarning"))
        return imdata, thdata

    def run(self):
        """
        Runs the main runtime loop for the program.
        """
        self.logger.info("Beginning ThermalCameraController run.")
        
        # Initialize video
        self._frameSource = createFrameSource(
            deviceInfo=self._deviceInfo,
            deviceIndex=self._deviceIndex,
            environment=self._env,
            logger=self.logger,
            ffmpegPath=self._ffmpegPath)
        self._frameSource.open()
        self.logger.info(f"Capture opened using the {self._frameSource.backendName} backend.")

        # Start main runtime loop
        self.logger.info("Starting main runtime loop")
        while self._frameSource.isOpen:
            frame = self._frameSource.read()
            if frame is not None:
                # Split frame into two parts: image data and thermal data
                imdata, thdata = self._splitFrameData(frame)
                if imdata is None or thdata is None or thdata.size == 0:
                    if not self._didLogFrameLayoutWarning:
                        self.logger.warning(
                            "Failed to split frame data into image and thermal components. "
                            f"Frame shape: {frame.shape}, imdata shape: {imdata.shape if imdata is not None else 'None'}, "
                            f"thdata shape: {thdata.shape if thdata is not None else 'None'}")
                        self._didLogFrameLayoutWarning = True
                    continue

                # Determine which data to use for temperature calculations
                # If swapped, the thermal data is in what we're calling 'imdata'
                temp_data = imdata if self._guiController.reverseOutput else thdata

                # Rotate the readings the same way the picture is rotated, so the floating
                # minimum and maximum markers land on the right spot in the displayed frame.
                temp_data = rotateFrameData(temp_data, self._guiController.rotationQuarterTurns)
                
                # Find the average temperature in the frame
                self._avgTemp = self.calculateAverageTemperature(temp_data)
                self._rawTemp = self.calculateRawTemperature(temp_data) # also updates byte order detection
                self._temp = self.calculateTemperature(temp_data)
                self._minTemp = self.calculateMinimumTemperature(temp_data)
                self._maxTemp = self.calculateMaximumTemperature(temp_data)

                displayTemp = convertTemperatureForDisplay(self._temp, self._temperatureUnit)
                displayMinTemp = convertTemperatureForDisplay(self._minTemp, self._temperatureUnit)
                displayMaxTemp = convertTemperatureForDisplay(self._maxTemp, self._temperatureUnit)
                displayAvgTemp = convertTemperatureForDisplay(self._avgTemp, self._temperatureUnit)
                displayThreshold = convertTemperatureDeltaForDisplay(self._guiController.threshold, self._temperatureUnit)

                # Draw GUI elements
                heatmap = self._guiController.drawGUI(
                    imdata=imdata,
                    thdata=thdata,
                    temp=displayTemp,
                    maxTemp=displayMaxTemp,
                    minTemp=displayMinTemp,
                    averageTemp=displayAvgTemp,
                    labelThreshold=displayThreshold,
                    isRecording=self._isRecording,
                    mcol=self._mcol,
                    mrow=self._mrow,
                    lcol=self._lcol,
                    lrow=self._lrow)

                # Check for recording
                if self._isRecording == True:
                    self._videoOut.write(heatmap)
                    
                # Check for quit and other inputs
                keyPress = cv2.waitKey(KEY_PRESS_DELAY) & 0xFF
                if keyPress == ord(KEY_QUIT):
                    # Check for recording and close out
                    self.logger.info("Quit key pressed. Exiting main loop.")
                    if self._isRecording == True:
                        self._videoOut.release()
                    self._frameSource.release()
                    return

                self._checkForKeyPress(keyPress=keyPress, img=heatmap)
                
                # Display image
                cv2.imshow(self._guiController.windowTitle, heatmap)
