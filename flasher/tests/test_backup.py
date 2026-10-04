"""backup.py: the Documents folder, naming, only-once, never overwritten, and
the unfinished-flash note."""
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
    assert backup.backup_dir(api=shell) == os.path.join("D:\\Docs", "TUNLstack pad backups")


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
