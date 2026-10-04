"""TUNLstack pad flasher: puts TUNLstack's firmware on a DOIO KB16 (rev2) or a
YMDK CV11, backs up what was there first, and can put the original back.

Modules
-------
devices     which pads are plugged in, in which mode, and what is refused
ping        the TUNL PING / BOOT commands and the firmware verdict
kb16        dfu-util and the one-time USB driver for the KB16's flashing mode
cv11        the CV11's UF2 drive: find it, copy the firmware, eject
backup      the backups folder (local app data), and the unfinished-flash note
restore     the original firmware: DOIO's public KB16 image, the CV11 backup
bundle      the files that travel with the flasher (firmware, helper programs)
controller  the step-by-step flow every front end drives
supportlog  flasher.log in the app-data folder: jobs, steps, errors, versions
cli         `python -m tunlpadflash --list | --flash | --restore | --update`

Windows only. Python standard library only; every Win32 call goes through a
private ``ctypes.WinDLL`` instance.
"""

__version__ = "1.0.0"
