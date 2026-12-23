"""spacedive: voice control of the desktop, local transcription and Codex vision."""
import os
import sys
from pathlib import Path

# The one place where the system is chosen. What touches it is in six files (system, perception, actions, screen_ocr, sheet, folders);
# on a Mac those in `mac` are found first, everything else is the same code. SPACEDIVE_PLATFORM=windows runs the Windows
# ones on a Mac, for the tests that have stand-ins for its libraries.
MAC = os.environ.get("SPACEDIVE_PLATFORM", sys.platform) == "darwin"
if MAC:
    __path__.insert(0, str(Path(__file__).parent / "mac"))
