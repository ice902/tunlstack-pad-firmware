"""backup.py: the backups folder (local app data, plus the Documents folder
earlier builds wrote, read only), naming, only-once, never overwritten, why a
backup failed, and the unfinished-flash note."""
import hashlib
import json
import os
from datetime import datetime

import pytest
from pathlib import Path

from tunlpadflash import backup

T1 = datetime(2026, 10, 3, 14, 5, 9)
T2 = datetime(2026, 10, 4, 9, 0, 0)


class FakeShell:
    def __init__(self, paths):
        self.paths = paths
        self.asked = []

    def get(self, guid):
        self.asked.append(guid)
        return self.paths[guid]


def test_documents_folder_via_known_folder_id():
    shell = FakeShell({backup.FOLDERID_DOCUMENTS: "D:\\Docs"})
    assert backup.documents_dir(api=shell) == "D:\\Docs"
    assert shell.asked == ["{FDD39AD0-238F-46AF-ADB4-6C85480369C7}"]
    assert backup.legacy_backup_dir(api=shell) == os.path.join("D:\\Docs",
                                                               "TUNLstack pad backups")


def test_new_backups_go_to_local_app_data_not_documents():
    # Windows Security's ransomware protection (Controlled folder access) guards
    # Documents and blocked the unsigned flasher there (rc2 sitting, event 1123);
    # local app data, where the note always lived unblocked, is not guarded.
    shell = FakeShell({backup.FOLDERID_LOCAL_APPDATA: "E:\\Local",
                       backup.FOLDERID_DOCUMENTS: "D:\\Docs"})
    assert backup.backup_dir(api=shell) == os.path.join("E:\\Local", "TUNLstack Pad Flasher",
                                                        "backups")
    assert shell.asked == ["{F1B32785-6FBA-4FCF-9D55-7B8E7F157091}"]
    assert backup.journal_path(api=shell) == os.path.join("E:\\Local", "TUNLstack Pad Flasher",
                                                          "in-progress.json")
    assert backup.state_dir(api=shell) == os.path.join("E:\\Local", "TUNLstack Pad Flasher")


def test_no_documents_folder_means_no_old_folder_to_read():
    class NoDocuments:
        def get(self, guid):
            raise OSError("SHGetKnownFolderPath failed")
    assert backup.legacy_backup_dirs(api=NoDocuments()) == []
    assert backup.legacy_backup_dirs(api=FakeShell({backup.FOLDERID_DOCUMENTS: "D:\\Docs"})) \
        == [os.path.join("D:\\Docs", "TUNLstack pad backups")]


def _old_backups(tmp_path):
    """What an earlier build left in Documents (the rc2 sitting's real files)."""
    old = tmp_path / "Documents" / "TUNLstack pad backups"
    old.mkdir(parents=True)
    image = os.urandom(4096)
    (old / "cv11-original-20261004-052557.uf2").write_bytes(image)
    (old / "cv11-original-20261004-052557.uf2.sha256").write_text(
        "%s  cv11-original-20261004-052557.uf2\n" % hashlib.sha256(image).hexdigest(),
        encoding="utf-8")
    (old / "kb16-original-20261004-055831.json").write_text('{"stock_id": "D010:1601"}\n',
                                                            encoding="utf-8")
    return old


def _snapshot(folder):
    return {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in sorted(folder.iterdir())}


def test_backups_in_the_old_documents_folder_still_count(tmp_path):
    old = _old_backups(tmp_path)
    before = _snapshot(old)
    store = backup.BackupStore(tmp_path / "state" / "backups", clock=lambda: T1, legacy=[old])
    assert store.folders == [tmp_path / "state" / "backups", old]
    assert store.newest_cv11_backup() == str(old / "cv11-original-20261004-052557.uf2")
    assert store.kb16_stock_id() == "D010:1601"
    assert store.has_backup("cv11") and store.has_backup("kb16")
    # ... so no second backup is taken, and the old files are never touched
    assert store.backup_cv11(_cv11_drive(tmp_path, b"something else")) is None
    assert store.backup_kb16("D010:1601") is None
    assert not (tmp_path / "state" / "backups").exists()
    assert _snapshot(old) == before


def test_new_backups_are_written_only_to_the_new_folder(tmp_path):
    old = tmp_path / "Documents" / "TUNLstack pad backups"          # not there: never made
    store = backup.BackupStore(tmp_path / "state" / "backups", clock=lambda: T1, legacy=[old])
    cv11 = store.backup_cv11(_cv11_drive(tmp_path, b"original"))
    kb16 = store.backup_kb16("D010:1601")
    assert os.path.dirname(cv11) == os.path.dirname(kb16) == str(tmp_path / "state" / "backups")
    assert not old.exists()


def test_the_newest_backup_wins_across_both_folders(tmp_path):
    old = _old_backups(tmp_path)
    store = backup.BackupStore(tmp_path / "state" / "backups", clock=lambda: T2, legacy=[old])
    new = store.folder
    new.mkdir(parents=True)
    data = b"newer copy"
    (new / "cv11-original-20261005-000000.uf2").write_bytes(data)
    (new / "cv11-original-20261005-000000.uf2.sha256").write_text(
        "%s  x\n" % hashlib.sha256(data).hexdigest(), encoding="utf-8")
    assert store.newest_cv11_backup() == str(new / "cv11-original-20261005-000000.uf2")
    (new / "cv11-original-20261005-000000.uf2").write_bytes(b"damaged")
    assert store.newest_cv11_backup() == str(old / "cv11-original-20261004-052557.uf2")


def _failing_create(exc):
    def create(path, data):
        raise exc
    return create


@pytest.mark.parametrize("exc,kind", [
    (PermissionError(13, "Access is denied"), backup.BLOCKED),          # ransomware protection
    (OSError(22, "Access is denied", None, 5), backup.BLOCKED),        # WinError 5
    (OSError(28, "No space left on device"), backup.FULL),
    (OSError(22, "There is not enough space on the disk", None, 112), backup.FULL),
    (OSError(22, "The network name cannot be found"), backup.OTHER),
])
def test_a_failed_backup_says_why(tmp_path, monkeypatch, exc, kind):
    monkeypatch.setattr(backup, "_create_exclusive", _failing_create(exc))
    store = backup.BackupStore(tmp_path / "bk", clock=lambda: T1)
    with pytest.raises(backup.BackupError) as err:
        store.backup_cv11(_cv11_drive(tmp_path, b"original"))
    assert err.value.kind == kind
    with pytest.raises(backup.BackupError) as err:
        store.backup_kb16("D010:1601")
    assert err.value.kind == kind


def test_a_pad_that_cant_be_read_is_not_a_disk_problem(tmp_path):
    d = tmp_path / "drive"
    d.mkdir()
    store = backup.BackupStore(tmp_path / "bk", clock=lambda: T1)
    with pytest.raises(backup.BackupError) as err:
        store.backup_cv11(str(d) + os.sep)                  # no CURRENT.UF2
    assert err.value.kind == backup.READ
    (d / "CURRENT.UF2").write_bytes(b"")
    with pytest.raises(backup.BackupError) as err:
        store.backup_cv11(str(d) + os.sep)
    assert err.value.kind == backup.READ


def test_guid_struct_layout():
    g = backup._guid(backup.FOLDERID_DOCUMENTS)
    assert (g.Data1, g.Data2, g.Data3) == (0xFDD39AD0, 0x238F, 0x46AF)
    assert bytes(g.Data4) == bytes.fromhex("ADB46C85480369C7")


def _cv11_drive(tmp_path, data=b"\x55" * 4096):
    d = tmp_path / "drive"
    d.mkdir(exist_ok=True)
    (d / "CURRENT.UF2").write_bytes(data)
    return str(d) + os.sep


def test_cv11_backup_naming_and_hash(tmp_path):
    store = backup.BackupStore(tmp_path / "bk", clock=lambda: T1)
    data = os.urandom(8192)
    path = store.backup_cv11(_cv11_drive(tmp_path, data))
    assert os.path.basename(path) == "cv11-original-20261003-140509.uf2"
    assert Path(path).read_bytes() == data
    side = (tmp_path / "bk" / "cv11-original-20261003-140509.uf2.sha256").read_text(encoding="utf-8")
    assert side == "%s  cv11-original-20261003-140509.uf2\n" % hashlib.sha256(data).hexdigest()
    assert store.has_backup("cv11")
    assert store.newest_cv11_backup() == path


def test_cv11_backup_only_once_never_overwritten(tmp_path):
    clock = iter([T1, T2])
    store = backup.BackupStore(tmp_path / "bk", clock=lambda: next(clock))
    first = store.backup_cv11(_cv11_drive(tmp_path, b"original"))
    assert store.backup_cv11(_cv11_drive(tmp_path, b"something else")) is None
    assert sorted(os.listdir(tmp_path / "bk")) == [
        "cv11-original-20261003-140509.uf2", "cv11-original-20261003-140509.uf2.sha256"]
    assert Path(first).read_bytes() == b"original"


def test_cv11_backup_without_current_uf2_fails_loudly(tmp_path):
    d = tmp_path / "drive"
    d.mkdir()
    store = backup.BackupStore(tmp_path / "bk", clock=lambda: T1)
    with pytest.raises(backup.BackupError):
        store.backup_cv11(str(d) + os.sep)
    assert not store.has_backup("cv11")


def test_damaged_cv11_backup_does_not_count(tmp_path):
    store = backup.BackupStore(tmp_path / "bk", clock=lambda: T1)
    path = store.backup_cv11(_cv11_drive(tmp_path, b"original"))
    with open(path, "wb") as fh:
        fh.write(b"tampered")
    assert not store.has_backup("cv11")
    assert store.newest_cv11_backup() is None


def test_kb16_record(tmp_path):
    store = backup.BackupStore(tmp_path / "bk", clock=lambda: T1)
    path = store.backup_kb16("D010:1601")
    assert os.path.basename(path) == "kb16-original-20261003-140509.json"
    assert json.loads(Path(path).read_text(encoding="utf-8")) == {"stock_id": "D010:1601"}
    assert store.kb16_stock_id() == "D010:1601"
    assert store.has_backup("kb16") and not store.has_backup("cv11")


def test_kb16_record_only_once(tmp_path):
    clock = iter([T1, T2])
    store = backup.BackupStore(tmp_path / "bk", clock=lambda: next(clock))
    first = store.backup_kb16("D010:1601")
    assert store.backup_kb16("D010:1601") is None
    assert sorted(os.listdir(tmp_path / "bk")) == [os.path.basename(first)]
    assert store.kb16_stock_id() == "D010:1601"


def test_kb16_record_rejects_unknown_ids(tmp_path):
    assert backup.KB16_STOCK_IDS == ("D010:1601",)
    store = backup.BackupStore(tmp_path / "bk", clock=lambda: T1)
    with pytest.raises(ValueError):
        store.backup_kb16("D010:1602")
    with pytest.raises(ValueError):
        store.backup_kb16("FEED:6060")            # QMK's placeholder id: never a KB16
    (tmp_path / "bk").mkdir(exist_ok=True)
    (tmp_path / "bk" / "kb16-original-20260101-000000.json").write_text(
        '{"stock_id": "1234:5678"}', encoding="utf-8")
    assert store.kb16_stock_id() is None


def test_journal_round_trip_and_expiry(tmp_path):
    now = [1000.0]
    j = backup.Journal(tmp_path / "state" / "in-progress.json", clock=lambda: now[0])
    assert j.read() is None
    j.write({"pad": "cv11", "flow": "flash"})
    assert j.read() == {"pad": "cv11", "flow": "flash", "started": 1000.0}
    now[0] += backup.JOURNAL_MAX_AGE_S + 1
    assert j.read() is None
    j.clear()
    assert not (tmp_path / "state" / "in-progress.json").exists()
    j.clear()                                            # idempotent


# --- Nothing the flasher writes lands in a ransomware-protected folder -------
# Windows' ransomware protection (Controlled Folder Access) blocks an unsigned
# program writing to Documents, Desktop, Pictures, Videos, Music and Favorites
# (and their OneDrive equivalents), and to any raw disk or volume. rc2 tripped
# it in Documents (backups), rc4 on the CV11's drive (the eject, gone in rc5:
# test_cv11.py). This asks Windows where those folders really are on this
# machine (read only) and checks every folder the flasher writes into.

CFA_PROTECTED = {
    "Documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
    "Desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
    "Pictures": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
    "Videos": "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}",
    "Music": "{4BD8D571-6D19-48D3-BE97-422220080E43}",
    "Favorites": "{1777F761-68AD-4D8A-87BD-30B759FA33DD}",
    "OneDrive": "{A52BBA46-E9E1-435F-B3D9-28DAA648C0F6}",
}


def _protected_roots():
    roots = {}
    for name, guid in CFA_PROTECTED.items():
        try:
            roots[name] = os.path.normcase(os.path.abspath(backup.known_folder(guid)))
        except OSError:
            pass                                  # e.g. no OneDrive on this machine
    return roots


def _flasher_write_folders():
    """Every folder the flasher (or its elevated helper) creates files in, as the
    release program resolves it, except the CV11's own drive (test_cv11.py)."""
    import tempfile
    from tunlpadflash import __main__ as entry, admindir, supportlog
    temp = tempfile.gettempdir()
    return {
        "app-data folder (note, last-command-output.txt)": backup.state_dir(),
        "backups": backup.backup_dir(),
        "unfinished-flash note": os.path.dirname(backup.journal_path()),
        "support log flasher.log": os.path.dirname(supportlog.default_path()),
        "command-line output": os.path.dirname(os.path.join(entry._state_dir(),
                                                            entry.OUTPUT_FILE)),
        "KB16 restore download (controller.restore_image)": os.path.join(temp, "tunlpadflash"),
        "helper hand-off folder (adminhelper._make_folder)": temp,
        "driver installer staging (admindir.stage)": admindir.program_data(),
    }


@pytest.mark.skipif(os.name != "nt", reason="asks Windows for its known folders")
def test_no_flasher_write_folder_is_ransomware_protected():
    protected = _protected_roots()
    assert "Documents" in protected and "Desktop" in protected
    bad = []
    for what, folder in _flasher_write_folders().items():
        folder = os.path.normcase(os.path.abspath(folder))
        for name, root in protected.items():
            if folder == root or folder.startswith(root.rstrip("\\") + "\\"):
                bad.append("%s -> %s (inside %s)" % (what, folder, name))
    assert bad == []


def test_the_flasher_write_folders_are_the_audited_ones():
    # A new write site must join _flasher_write_folders (and the audit) above.
    import re
    pkg = Path(backup.__file__).resolve().parent
    sites = []
    pat = re.compile(r"open\(.*[\"'](w|wb|a|ab|xb|x)[\"']|\.mkdir\(|makedirs\(|os\.replace\("
                     r"|shutil\.copy|mkdtemp\(|CreateDirectoryW\(")
    for path in sorted(pkg.glob("*.py")):
        for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pat.search(line) and not line.lstrip().startswith("#"):
                sites.append("%s:%s" % (path.name, line.strip()))
    assert len(sites) == len(AUDITED_WRITE_SITES), "\n".join(sites)
    for site, expected in zip(sites, AUDITED_WRITE_SITES):
        assert site.startswith(expected), (site, expected)


# file:start of the line, in file order. Where each writes: see the comment.
AUDITED_WRITE_SITES = [
    "__main__.py:os.makedirs(folder",               # app-data folder
    "__main__.py:return open(os.path.join(folder, OUTPUT_FILE)",  # last-command-output.txt
    "admindir.py:if not kernel32.CreateDirectoryW(",  # %ProgramData%, admins-only
    "admindir.py:shutil.copyfile(",                  # into that folder
    "adminhelper.py:with open(part",                 # helper folder in %TEMP%
    "adminhelper.py:os.replace(part",                # same
    "adminhelper.py:return tempfile.mkdtemp(",       # %TEMP%
    "backup.py:with open(path, \"xb\")",              # backups, app data
    "backup.py:self.folder.mkdir(",                  # backups folder, app data
    "backup.py:self.folder.mkdir(",                  # same
    "backup.py:self.path.parent.mkdir(",             # unfinished-flash note, app data
    "backup.py:with open(tmp, \"w\"",                 # same
    "backup.py:os.replace(tmp",                      # same
    "cv11.py:with open(dst, \"wb\")",                 # the CV11's UF2 drive (removable)
    "restore.py:os.makedirs(workdir",                # %TEMP%\tunlpadflash
    "restore.py:with open(path, \"wb\")",             # same
    "supportlog.py:os.makedirs(",                    # app-data folder
    "supportlog.py:os.replace(self.path",            # flasher.log rotation
    "supportlog.py:with open(self.path, \"a\"",       # flasher.log
]
