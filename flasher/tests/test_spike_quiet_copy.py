"""spike/quiet_copy.py: the image check that guards the CV11 quiet-copy experiment,
and the writer against a local folder (no pad)."""
import struct

import pytest

from spike import quiet_copy as q


def block(no, total, addr=0x08004000, magic0=q.UF2_MAGIC0):
    head = struct.pack("<8I", magic0, q.UF2_MAGIC1, 0x2000, addr + 256 * no, 256, no, total,
                       0x5EE21072)
    return head + bytes(476) + struct.pack("<I", q.UF2_MAGIC_END)


def image(n, **kw):
    return b"".join(block(i, n, **kw) for i in range(n))


def test_a_well_formed_set_is_counted():
    assert q.check_image(image(3)) == 3


@pytest.mark.parametrize("data", [
    b"",
    image(2)[:-1],                                    # not whole blocks
    image(2, magic0=0x12345678),                      # not UF2
    block(0, 2) + block(0, 2),                        # numbering
    block(0, 3) + block(1, 3),                        # missing block
    image(2, addr=0x08000000),                        # the bootloader's 16 KB
])
def test_anything_else_is_refused(data):
    with pytest.raises(q.CopyError):
        q.check_image(data)


def test_writer_produces_the_exact_bytes(tmp_path):
    data = image(8)                                   # 4 KiB: aligned for any sector size
    dst = tmp_path / q.DEST_NAME
    q.quiet_copy(data, str(dst), lambda line: None)
    assert dst.read_bytes() == data
