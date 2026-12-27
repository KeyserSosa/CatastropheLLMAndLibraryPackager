"""Just enough GPT (GUID partition table) handling for the boot card, in plain Python.

After a disk image is written to a bigger card, its partition table still describes the image's size:
the backup copy sits in the middle of the card and the rest is unused. fill_rest() moves the backup to
the real end of the card and adds one partition over all the free space (formatted as exFAT later)."""
import os
import struct
import uuid
import zlib

SECTOR = 512
BASIC_DATA = uuid.UUID("EBD0A0A2-B9E5-4433-87C0-68B6B72699C7")   # what Windows/macOS/Linux expect for exFAT
LINUX_DATA = uuid.UUID("0FC63DAF-8483-4772-8E79-3D69D8477DE4")   # Linux filesystem (ext4)
HDR = struct.Struct("<8sIIIIQQQQ16sQIII")


def _read(f, lba, count=1):
    f.seek(lba * SECTOR)
    return f.read(count * SECTOR)


def _write(f, lba, data):
    f.seek(lba * SECTOR)
    f.write(data)


def read_table(f):
    raw = _read(f, 1)
    h = list(HDR.unpack_from(raw))
    if h[0] != b"EFI PART":
        raise ValueError("no GPT partition table found (was the image written?)")
    n, size, entries_lba = h[11], h[12], h[10]
    entries = _read(f, entries_lba, (n * size + SECTOR - 1) // SECTOR)[:n * size]
    if zlib.crc32(entries) & 0xFFFFFFFF != h[13]:
        raise ValueError("GPT partition entries are damaged (checksum mismatch)")
    return h, entries


def partitions(f):
    h, entries = read_table(f)
    size = h[12]
    out = []
    for i in range(h[11]):
        e = entries[i * size:(i + 1) * size]
        if e[:16] != b"\0" * 16:
            first, last = struct.unpack_from("<QQ", e, 32)
            name = e[56:128].decode("utf-16-le").rstrip("\0")
            out.append({"index": i, "type": uuid.UUID(bytes_le=e[:16]), "first": first, "last": last, "name": name})
    return out


def _header(h, entries):
    h = list(h)
    h[13] = zlib.crc32(entries) & 0xFFFFFFFF
    h[3] = 0
    raw = bytearray(HDR.pack(*h))
    struct.pack_into("<I", raw, 16, zlib.crc32(bytes(raw[:h[2]])) & 0xFFFFFFFF)
    return bytes(raw) + b"\0" * (SECTOR - len(raw))


def free_after_last(path, disk_sectors):
    """Sectors free after the last partition (with the backup GPT at the real end of the disk)."""
    with open(path, "rb") as f:
        h, _ = read_table(f)
        last = max([p["last"] for p in partitions(f)] + [h[7] - 1])
    entry_sectors = (h[11] * h[12] + SECTOR - 1) // SECTOR
    return max(0, disk_sectors - 2 - entry_sectors - last)


def fill_rest(path, disk_sectors, name="LOCALLLM", type_guid=BASIC_DATA, align=2048, size_sectors=None):
    """Moves the backup GPT to the end of the disk and adds a partition after the last one: over all
    the free space, or `size_sectors` of it. Returns (partition number starting at 1, first LBA, last LBA)."""
    with open(path, "r+b", buffering=0) as f:
        h, entries = read_table(f)
        n, size = h[11], h[12]
        entry_sectors = (n * size + SECTOR - 1) // SECTOR
        last_usable = disk_sectors - 1 - entry_sectors - 1
        parts = partitions(f)
        start = max([p["last"] for p in parts] + [h[7] - 1]) + 1
        start = (start + align - 1) // align * align
        end = last_usable // align * align - 1 if (last_usable + 1) % align else last_usable
        if size_sectors:
            end = min(end, start + size_sectors // align * align - 1)
        if end - start < 2048 * 64:   # under 64 MB of room
            raise ValueError("no room for the data area: the card isn't bigger than the image")
        used = {p["index"] for p in parts}
        slot = next(i for i in range(n) if i not in used)
        e = bytearray(size)
        e[:16] = type_guid.bytes_le
        e[16:32] = uuid.uuid4().bytes_le
        struct.pack_into("<QQQ", e, 32, start, end, 0)
        nm = name.encode("utf-16-le")[:72]
        e[56:56 + len(nm)] = nm
        entries = entries[:slot * size] + bytes(e) + entries[(slot + 1) * size:]
        # primary header + entries
        h[5], h[6], h[8], h[10] = 1, disk_sectors - 1, last_usable, 2
        _write(f, 2, entries + b"\0" * (entry_sectors * SECTOR - len(entries)))
        _write(f, 1, _header(h, entries))
        # backup entries + header at the real end of the disk
        b = list(h)
        b[5], b[6], b[10] = disk_sectors - 1, 1, disk_sectors - 1 - entry_sectors
        _write(f, b[10], entries + b"\0" * (entry_sectors * SECTOR - len(entries)))
        _write(f, disk_sectors - 1, _header(b, entries))
        # protective MBR covers the whole disk
        mbr = bytearray(_read(f, 0))
        if mbr[510:512] == b"\x55\xaa" and mbr[446 + 4] == 0xEE:
            struct.pack_into("<I", mbr, 446 + 12, min(disk_sectors - 1, 0xFFFFFFFF))
            _write(f, 0, bytes(mbr))
        os.fsync(f.fileno())
    return slot + 1, start, end
