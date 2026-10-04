"""A pretend USB world for controller and CLI tests: pads that change mode when
the flow tells the person to hold a key or replug, a fake clock, and real
backup/journal files under a temp folder. No hardware, no helper programs."""
import os
from datetime import datetime

from tunlpadflash import backup, bundle, cv11, devices, kb16, ping, restore, supportlog
from tunlpadflash.devices import Snapshot, UsbDevice, Volume

GOOD_INFO = "UF2 Bootloader v2.1.1-dirty\nModel: MT KB\nBoard-ID: STM32F103-blue-pill-v0\n"
OTHER_MTKB_INFO = "UF2 Bootloader v2.1.1\nModel: MT KB\nBoard-ID: STM32F401-blackpill-v0\n"
STOCK_IDENT = {"kb16": "D010:1601", "cv11": "45D4:1101"}


class FakePad:
    def __init__(self, world, pad, firmware="stock", app_ident=None, n=0):
        self.world = world
        self.pad = pad
        self.firmware = firmware                    # stock | tunl | stale | newer
        if app_ident is None:
            app_ident = devices.OURS[pad] if firmware != "stock" else STOCK_IDENT[pad]
        self.stock_ident = app_ident if firmware == "stock" else STOCK_IDENT[pad]
        self.app_ident = app_ident
        self.mode = "app"                           # app | bootloader | waiting | dark | gone
        # waiting (KB16): written, its bootloader in dfuMANIFEST-WAIT-RESET: still
        # listed as 1EAF:0003, but it takes no new download; a reset or replug
        # starts the firmware on it
        self.path = ("hid#%s#%d" % (pad, n)).encode()
        self.current = b"STOCK-CV11-IMAGE" * 64      # what CURRENT.UF2 holds
        self.drive = None
        if pad == "cv11":
            d = os.path.join(world.tmp, "drive-%d" % n)
            os.makedirs(d)
            self.drive = d + os.sep
        self.on_key_hold = "bootloader"             # bootloader | nothing | rev1 | stay
        self.writes = []

    # what Windows would show
    def snapshot_parts(self, hid, usb, vols):
        if self.mode == "app":
            vid, pid = devices.parse_ident(self.app_ident)
            usb.append(UsbDevice("USB\\VID_%04X&PID_%04X\\%s" % (vid, pid, self.path.decode()),
                                 vid, pid, 0x0002, "usbccgp"))
            hid.append({"vendor_id": vid, "product_id": pid, "usage_page": 0x01,
                        "usage": 0x06, "path": self.path + b"-kbd"})
            hid.append({"vendor_id": vid, "product_id": pid, "usage_page": 0xFF60,
                        "usage": 0x61, "path": self.path})
        elif self.mode in ("bootloader", "waiting"):
            if self.pad == "kb16":
                usb.append(UsbDevice("USB\\VID_1EAF&PID_0003\\x", 0x1EAF, 0x0003, 0x0201,
                                     "WinUSB" if self.world.driver_installed else ""))
            else:
                self._write_drive()
                usb.append(UsbDevice("USB\\VID_1209&PID_DB42\\x", 0x1209, 0xDB42, 0x0211,
                                     "USBSTOR"))
                vols.append(Volume(self.drive, GOOD_INFO))
        elif self.mode == "rev1":
            usb.append(UsbDevice("USB\\VID_03EB&PID_2FF4\\x", 0x03EB, 0x2FF4, 0x0000, ""))

    def _write_drive(self):
        os.makedirs(self.drive, exist_ok=True)
        with open(os.path.join(self.drive, "INFO_UF2.TXT"), "w", encoding="utf-8") as fh:
            fh.write(GOOD_INFO)
        with open(os.path.join(self.drive, "CURRENT.UF2"), "wb") as fh:
            fh.write(self.current)

    def write_image(self, path):
        self.writes.append(path)
        if path in self.world.our_paths:
            self.firmware = "tunl"
            self.current = b"TUNL-IMAGE"
        else:
            self.firmware = "stock"
            with open(path, "rb") as fh:
                self.current = fh.read()
        self.mode = "dark"                          # needs the replug to come back


class FakePorts:
    def __init__(self, tmp_path, driver_installed=True):
        self.tmp = str(tmp_path)
        self.pads = []
        self.extra_usb = []
        self.extra_vols = []
        self.driver_installed = driver_installed
        self.driver_results = []                   # queued DriverResult statuses
        self.flash_ok = True
        self.copy_ok = True
        self.boot_result = ping.BOOT_SENT
        self.unreachable = set()                   # pad paths that can't be opened
        self.replug_returns = True
        self.finish_result = kb16.FINISH_SENT      # what the KB16 port reset reports
        self.finish_returns = True                 # ...and whether the pad then starts
        self.install_stays = []                    # kb16_install_driver's ``stay`` per call
        self.helper_waiting = False                # an elevated helper waits to reset
        self.finish_via = []                       # per kb16_finish: "helper" | "prompt"
        self.clock = 0.0
        self.key_holds = 0
        self.calls = []
        # new backups in the app-data folder; the Documents one earlier builds used
        self.backup_folder = os.path.join(self.tmp, "state", backup.BACKUPS_DIRNAME)
        self.legacy_backup_folder = os.path.join(self.tmp, "Documents", backup.DIRNAME)
        self.backups = backup.BackupStore(self.backup_folder,
                                          clock=lambda: datetime(2026, 10, 3, 12, 0, 0),
                                          legacy=[self.legacy_backup_folder])
        self.journal = backup.Journal(os.path.join(self.tmp, "state", "in-progress.json"),
                                      clock=lambda: 1000.0 + self.clock)
        self.log = supportlog.Log(os.path.join(self.tmp, "state", supportlog.LOG_NAME))
        fw = os.path.join(self.tmp, "fw")
        os.makedirs(fw)
        self.images = {}
        for pad, ext in (("kb16", "bin"), ("cv11", "uf2")):
            p = os.path.join(fw, "tunlstack-%s-1.0.0.%s" % (pad, ext))
            with open(p, "wb") as fh:
                fh.write(b"UF2\nTUNL-" + pad.encode())
            self.images[pad] = bundle.Image(pad, p, bundle.sha256_file(p), "1.0.0")
        self.our_paths = {img.path for img in self.images.values()}
        self.restore_images = {}
        self.restore_data = {}
        self.restore_errors = {}

    def add(self, pad, firmware="stock", **kw):
        p = FakePad(self, pad, firmware, n=len(self.pads), **kw)
        self.pads.append(p)
        return p

    # the person following the steps
    def react(self, step):
        if step.id == "instruct_key_hold":
            target = step.image.split("-")[0]           # "kb16-hold" -> "kb16"
            self.key_holds += 1
            for p in self.pads:
                if p.pad == target and p.mode in ("app", "dark", "gone"):
                    if p.on_key_hold == "bootloader":
                        p.mode = "bootloader"
                    elif p.on_key_hold == "rev1":
                        p.mode = "rev1"
                    elif p.on_key_hold == "gone":
                        p.mode = "gone"
        if step.id == "instruct_replug" and self.replug_returns:
            for p in self.pads:
                if p.mode in ("dark", "waiting"):
                    p.mode = "app"
                    p.app_ident = devices.OURS[p.pad] if p.firmware != "stock" else p.stock_ident

    # -- Ports --------------------------------------------------------------
    def scan(self, hid=True):
        self.calls.append(("scan", hid))
        h, u, v = [], list(self.extra_usb), list(self.extra_vols)
        for p in self.pads:
            p.snapshot_parts(h, u, v)
        return Snapshot(hid=tuple(h) if hid else (), usb=tuple(u), volumes=tuple(v))

    def _pad_by_path(self, path):
        return [p for p in self.pads if p.path == path][0]

    def probe(self, found):
        p = self._pad_by_path(found.path_or_drive)
        self.calls.append(("probe", p.pad))
        if p.path in self.unreachable or p.mode != "app":
            return ping.Probe(p.pad, ping.UNREACHABLE, None, "Access is denied")
        if p.firmware == "stock":
            return ping.Probe(p.pad, ping.STOCK, None)
        proto = ping.PROTOCOL[p.pad] + {"tunl": 0, "stale": -1, "newer": 1}[p.firmware]
        return ping.Probe(p.pad, p.firmware, proto)

    def send_boot(self, found):
        p = self._pad_by_path(found.path_or_drive)
        self.calls.append(("send_boot", p.pad))
        if ping.boot_ok(self.boot_result):
            p.mode = "bootloader"
        return self.boot_result

    def kb16_driver_ready(self):
        self.calls.append(("driver_ready",))
        return self.driver_installed and any(p.pad == "kb16" and p.mode == "bootloader"
                                             for p in self.pads)

    def kb16_install_driver(self, stay=False):
        self.calls.append(("install_driver",))
        self.install_stays.append(stay)
        status = self.driver_results.pop(0) if self.driver_results else kb16.DRIVER_INSTALLED
        if status == kb16.DRIVER_INSTALLED:
            self.driver_installed = True
        # with ``stay`` the elevated helper waits for the port reset (one prompt)
        self.helper_waiting = stay and status == kb16.DRIVER_INSTALLED
        return kb16.DriverResult(status, status == kb16.DRIVER_INSTALLED and self.kb16_driver_ready(),
                                 helper=self.helper_waiting)

    def kb16_flash(self, path, on_attempt):
        self.calls.append(("kb16_flash", path))
        on_attempt(1, 20)
        ready = [p for p in self.pads if p.pad == "kb16" and p.mode == "bootloader"]
        if not self.flash_ok or not self.driver_installed or not ready:
            return kb16.FlashResult(False, 20, "No DFU capable USB device available")
        p = ready[0]
        p.write_image(path)
        return kb16.FlashResult(True, 1, "Download done.")

    def kb16_finish(self, instance_id):
        # "prompt": a new administrator prompt; "helper": the driver install's helper
        self.calls.append(("kb16_finish", instance_id))
        self.finish_via.append("helper" if self.helper_waiting else "prompt")
        self.helper_waiting = False
        if self.finish_result == kb16.FINISH_SENT and self.finish_returns:
            for p in self.pads:
                if p.pad == "kb16" and p.mode in ("dark", "waiting"):
                    p.mode = "app"
                    p.app_ident = devices.OURS[p.pad] if p.firmware != "stock" else p.stock_ident
        return self.finish_result

    def kb16_release(self):
        self.calls.append(("kb16_release",))
        self.helper_waiting = False

    def cv11_flash(self, path, drive):
        self.calls.append(("cv11_flash", path, drive))
        if not self.copy_ok:
            return cv11.CopyResult(False, error="The device is not ready")
        p = [p for p in self.pads if p.drive == drive][0]
        p.write_image(path)
        return cv11.CopyResult(True)

    def read_uf2_info(self, drive):
        return cv11.read_info(drive) if any(p.drive == drive and p.mode == "bootloader"
                                            for p in self.pads) else None

    def firmware_image(self, pad):
        return self.images[pad]

    def restore_image(self, pad):
        self.calls.append(("restore_image", pad))
        if pad in self.restore_errors:
            raise self.restore_errors[pad]
        img = self.restore_images[pad]
        if img.temporary and not os.path.exists(img.path):       # downloaded again
            with open(img.path, "wb") as fh:
                fh.write(self.restore_data[pad])
        return img

    def file_image(self, pad, path):
        return restore.file_image(pad, path)

    def discard_image(self, image):
        self.calls.append(("discard_image", image.path))
        if image.temporary and os.path.exists(image.path):
            os.remove(image.path)

    def sha256_file(self, path):
        return bundle.sha256_file(path)

    def sleep(self, s):
        self.clock += s

    def monotonic(self):
        return self.clock

    # -- helpers for assertions ------------------------------------------------
    def written(self):
        return [c for c in self.calls if c[0] in ("kb16_flash", "cv11_flash")]


def make_restore_image(ports, pad, data=b"UF2\nORIGINAL", temporary=None):
    """The original image Restore gets: for a KB16 a download (temporary), as
    restore.kb16_image returns it; for a CV11 the backup (kept)."""
    path = os.path.join(ports.tmp, "orig-%s.%s" % (pad, "bin" if pad == "kb16" else "uf2"))
    with open(path, "wb") as fh:
        fh.write(data)
    if temporary is None:
        temporary = pad == "kb16"
    img = restore.RestoreImage(pad, path, bundle.sha256_file(path), "test", temporary=temporary)
    ports.restore_images[pad] = img
    ports.restore_data[pad] = data
    return img
