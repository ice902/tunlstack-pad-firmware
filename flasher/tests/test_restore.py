"""restore.py: where the original firmware comes from, and every refusal."""
import gzip
import hashlib
import os
from datetime import datetime

import pytest
from pathlib import Path

from tunlpadflash import backup, restore

T1 = datetime(2026, 10, 3, 14, 5, 9)


def test_kb16_v2_hash_pinned():
    name, sha = restore.KB16_STOCK["D010:1601"]
    assert name == "kb16-01_v2.bin"
    assert sha == "0d1f21580b81d88f0e9e4a1bb87ae5a7a96f72677d12864651b6a0624cccac01"
    # every stock id a backup note can name has a pinned image, and only those
    assert tuple(restore.KB16_STOCK) == backup.KB16_STOCK_IDS == ("D010:1601",)
    assert restore.KB16_DEFAULT_STOCK in restore.KB16_STOCK
    assert restore.DOIO_BASE_URL == "https://wiki.keebmonkey.com/doiofirmware/"


def _store(tmp_path, stock=None):
    store = backup.BackupStore(tmp_path / "bk", clock=lambda: T1)
    if stock:
        store.backup_kb16(stock)
    return store


def test_kb16_restore_downloads_and_checks_the_hash(tmp_path, monkeypatch):
    data = b"doio stock image"
    monkeypatch.setitem(restore.KB16_STOCK, "D010:1601",
                        ("kb16-01_v2.bin", hashlib.sha256(data).hexdigest()))
    urls = []

    def fetcher(url):
        urls.append(url)
        return data

    img = restore.kb16_image(_store(tmp_path, "D010:1601"), str(tmp_path / "work"), fetcher)
    assert urls == ["https://wiki.keebmonkey.com/doiofirmware/kb16-01_v2.bin"]
    assert Path(img.path).read_bytes() == data
    assert img.sha256 == hashlib.sha256(data).hexdigest()


def test_only_the_kb16_download_is_temporary(tmp_path, monkeypatch):
    fetcher, _ = _doio(monkeypatch)
    assert restore.kb16_image(_store(tmp_path), str(tmp_path / "w"), fetcher).temporary
    store = _store(tmp_path)
    _cv11_backup(store, tmp_path, b"backup", T1)
    assert not restore.cv11_image(store).temporary            # the person's backup: kept
    own = tmp_path / "mine.uf2"
    own.write_bytes(b"UF2\nmine")
    assert not restore.file_image("cv11", str(own)).temporary   # the person's file: kept


def test_kb16_restore_refuses_a_hash_mismatch(tmp_path):
    work = tmp_path / "work"
    with pytest.raises(restore.RestoreError) as err:
        restore.kb16_image(_store(tmp_path, "D010:1601"), str(work), lambda url: b"not doio's")
    assert "doesn't match" in str(err.value)
    assert not err.value.retry
    assert not work.exists() or os.listdir(work) == []


def _doio(monkeypatch, data=b"doio stock image"):
    """DOIO's kb16-01_v2.bin, played by ``data`` (its pin rewritten to match)."""
    monkeypatch.setitem(restore.KB16_STOCK, "D010:1601",
                        ("kb16-01_v2.bin", hashlib.sha256(data).hexdigest()))
    urls = []

    def fetcher(url):
        urls.append(url)
        return data
    return fetcher, urls


def test_kb16_restore_without_a_note_uses_doios_kb16_01_v2(tmp_path, monkeypatch):
    # Another PC, a reinstall, a pad flashed some other way: no note, and the one
    # supported stock KB16 (D010:1601) still has exactly one original image.
    assert restore.KB16_DEFAULT_STOCK == "D010:1601"
    fetcher, urls = _doio(monkeypatch)
    img = restore.kb16_image(_store(tmp_path), str(tmp_path / "w"), fetcher)
    assert urls == ["https://wiki.keebmonkey.com/doiofirmware/kb16-01_v2.bin"]
    assert Path(img.path).read_bytes() == b"doio stock image"
    assert img.source == "DOIO kb16-01_v2.bin"


def test_kb16_restore_without_a_note_still_checks_the_pin(tmp_path):
    work = tmp_path / "w"
    with pytest.raises(restore.RestoreError, match="doesn't match") as err:
        restore.kb16_image(_store(tmp_path), str(work), lambda url: b"not doio's")
    assert not err.value.retry
    assert not work.exists() or os.listdir(work) == []


def test_kb16_restore_ignores_an_old_feed_6060_note(tmp_path, monkeypatch):
    # A note an earlier build wrote for QMK's placeholder id names no KB16: it
    # counts as no note, so the restore takes DOIO's kb16-01_v2.bin.
    fetcher, urls = _doio(monkeypatch)
    store = _store(tmp_path)
    (tmp_path / "bk").mkdir(exist_ok=True)
    (tmp_path / "bk" / "kb16-original-20261001-000000.json").write_text(
        '{"stock_id": "FEED:6060"}\n', encoding="utf-8")
    restore.kb16_image(store, str(tmp_path / "w"), fetcher)
    assert urls == ["https://wiki.keebmonkey.com/doiofirmware/kb16-01_v2.bin"]


def test_kb16_restore_reads_the_note_when_there_is_one(tmp_path, monkeypatch):
    fetcher, urls = _doio(monkeypatch)
    calls = []
    store = _store(tmp_path, "D010:1601")
    real = store.kb16_stock_id
    store.kb16_stock_id = lambda: calls.append(1) or real()
    restore.kb16_image(store, str(tmp_path / "w"), fetcher)
    assert calls and urls == ["https://wiki.keebmonkey.com/doiofirmware/kb16-01_v2.bin"]


def test_kb16_restore_download_failure_is_retryable(tmp_path):
    def fetcher(url):
        raise OSError("no network")

    with pytest.raises(restore.RestoreError) as err:
        restore.kb16_image(_store(tmp_path, "D010:1601"), str(tmp_path / "w"), fetcher)
    assert err.value.retry and "internet" in str(err.value)


class _Response:
    """What urlopen hands fetch(): a body and its headers."""
    def __init__(self, body, encoding=None):
        self.body = body
        self.headers = {"Content-Encoding": encoding} if encoding else {}

    def read(self, n):
        return self.body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _serve(monkeypatch, body, encoding=None):
    monkeypatch.setattr(restore.urllib.request, "urlopen",
                        lambda req, timeout=None: _Response(body, encoding))


def test_fetch_unpacks_a_gzip_encoded_download_so_the_pin_passes(tmp_path, monkeypatch):
    # DOIO's server sends the image gzip-compressed even when asked not to;
    # the pinned hash is of the unpacked file.
    data = b"doio stock image" * 500
    _doio(monkeypatch, data)
    _serve(monkeypatch, gzip.compress(data), "gzip")
    img = restore.kb16_image(_store(tmp_path), str(tmp_path / "w"), restore.fetch)
    assert Path(img.path).read_bytes() == data
    assert img.sha256 == hashlib.sha256(data).hexdigest()


def test_fetch_refuses_a_gzip_download_that_unpacks_past_the_limit(monkeypatch):
    bomb = gzip.compress(b"\0" * (restore.MAX_IMAGE_BYTES + 1))
    assert len(bomb) < restore.MAX_IMAGE_BYTES
    _serve(monkeypatch, bomb, "gzip")
    with pytest.raises(OSError, match="larger"):
        restore.fetch(restore.DOIO_BASE_URL + "kb16-01_v2.bin")


def test_fetch_returns_a_plain_download_unchanged(monkeypatch):
    body = gzip.compress(b"looks like gzip, sent as is")
    _serve(monkeypatch, body)
    assert restore.fetch(restore.DOIO_BASE_URL + "kb16-01_v2.bin") == body
    _serve(monkeypatch, b"compressed some other way", "br")
    assert restore.fetch(restore.DOIO_BASE_URL + "kb16-01_v2.bin") == b"compressed some other way"


@pytest.mark.parametrize("body", [
    gzip.compress(b"doio stock image" * 500)[:-20],      # cut short
    b"\x1f\x8b\x08\x00 not gzip at all",                 # garbled
])
def test_a_truncated_or_garbled_gzip_download_is_refused_and_nothing_written(
        tmp_path, monkeypatch, body):
    _doio(monkeypatch, b"doio stock image" * 500)
    _serve(monkeypatch, body, "gzip")
    with pytest.raises(OSError):
        restore.fetch(restore.DOIO_BASE_URL + "kb16-01_v2.bin")
    work = tmp_path / "w"
    with pytest.raises(restore.RestoreError) as err:
        restore.kb16_image(_store(tmp_path), str(work), restore.fetch)
    assert err.value.retry
    assert not work.exists() or os.listdir(work) == []


def _cv11_backup(store, tmp_path, data, when):
    store.clock = lambda: when
    # bypass only-once to set up two backups of different ages
    path = store._free_name("cv11-original", ".uf2")
    store.folder.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    store._sidecar(path).write_text("%s  %s\n" % (hashlib.sha256(data).hexdigest(), path.name),
                                    encoding="utf-8")
    return str(path)


def test_cv11_restore_uses_newest_backup_whose_hash_matches(tmp_path):
    store = _store(tmp_path)
    older = _cv11_backup(store, tmp_path, b"older", datetime(2026, 10, 1, 1, 1, 1))
    newer = _cv11_backup(store, tmp_path, b"newer", datetime(2026, 10, 2, 1, 1, 1))
    assert restore.cv11_image(store).path == newer
    with open(newer, "wb") as fh:
        fh.write(b"damaged")
    img = restore.cv11_image(store)
    assert img.path == older and img.sha256 == hashlib.sha256(b"older").hexdigest()


def test_cv11_restore_without_backup(tmp_path):
    with pytest.raises(restore.RestoreError, match="no backup"):
        restore.cv11_image(_store(tmp_path))


def test_cv11_restore_reads_the_backup_an_earlier_build_left_in_documents(tmp_path):
    old = backup.BackupStore(tmp_path / "Documents" / "TUNLstack pad backups", clock=lambda: T1)
    saved = _cv11_backup(old, tmp_path, b"the original", T1)
    store = backup.BackupStore(tmp_path / "state" / "backups", legacy=[old.folder])
    img = restore.cv11_image(store)
    assert img.path == saved and img.sha256 == hashlib.sha256(b"the original").hexdigest()
    kb16 = backup.BackupStore(tmp_path / "state" / "backups", legacy=[old.folder])
    old.backup_kb16("D010:1601")
    assert kb16.kb16_stock_id() == "D010:1601"


def test_cv11_restore_without_backup_says_where_it_looked(tmp_path):
    store = backup.BackupStore(tmp_path / "new", legacy=[tmp_path / "old"])
    with pytest.raises(restore.RestoreError) as err:
        restore.cv11_image(store)
    text = str(err.value)
    assert str(tmp_path / "new") in text and str(tmp_path / "old") in text
    assert text.endswith(restore.NOTHING_WRITTEN)


def test_file_image_checks_type(tmp_path):
    uf2 = tmp_path / "mine.uf2"
    uf2.write_bytes(b"UF2\n" + b"\0" * 508)
    img = restore.file_image("cv11", str(uf2))
    assert img.sha256 == hashlib.sha256(uf2.read_bytes()).hexdigest()
    with pytest.raises(restore.RestoreError):
        restore.file_image("kb16", str(uf2))                 # wrong extension for a KB16
    bad = tmp_path / "bad.uf2"
    bad.write_bytes(b"MZ not a uf2")
    with pytest.raises(restore.RestoreError):
        restore.file_image("cv11", str(bad))
    with pytest.raises(restore.RestoreError):
        restore.file_image("kb16", str(tmp_path / "missing.bin"))
