"""The release program's entry point (PyInstaller freezes a script, not a
package): the same as ``python -m tunlpadflash``."""
import sys

from tunlpadflash.__main__ import run

sys.exit(run())
