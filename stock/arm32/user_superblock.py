"""Inspect ext filesystem headers in local AO5 backup files, without mounting.

The only inputs to a read location are the observed p10 offset and one of
three fixed geometry profiles. Never follow an inode, journal or other pointer.
"""
import struct

from . import layout, user_mount

SIZE = 1024
OFFSET = user_mount.OFFSET + SIZE
LIMIT = user_mount.LOOP_SECTORS * layout.SECTOR
# Relative to p10. Group one holds a spare superblock for these profiles.
SPARES = {block: user_mount.OFFSET + (8 * block + int(block == 1024)) * block
          for block in (1024, 2048, 4096)}
# Requested features from the local Amaro 5.20.3 system image. They are a
# comparison, never a requirement for a valid backup of another release.
ARCHIVE_MASKS = (0x3C, 0x102C2, 0x46B)
DEMO_MASKS = (0, 0x42, 3)
RECOVER = 0x4
CSUM = 0x400


class _Unsupported(ValueError):
    pass


def _crc32c(data):
    """Linux ext4 primary and spare header CRC32C, no final complement."""
    crc = 0xffffffff
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x82f63b78 if crc & 1 else 0)
    return crc


def _header(raw, group):
    if type(raw) is not bytes or len(raw) != SIZE:
        raise ValueError("short header")

    def u16(pos):
        return struct.unpack_from("<H", raw, pos)[0]

    def u32(pos):
        return struct.unpack_from("<I", raw, pos)[0]

    if u16(56) != 0xef53 or u16(90) != group:
        raise ValueError("magic or group number")
    compat, incompat, ro = struct.unpack_from("<3I", raw, 92)
    checksummed = bool(ro & CSUM)
    if checksummed and (raw[0x175] != 1 or u32(1020) != _crc32c(raw[:1020])):
        raise ValueError("superblock checksum")
    if not checksummed and (raw[0x175] or u32(1020) or incompat & 0x2000):
        raise ValueError("inconsistent checksum fields")
    if u32(76) != 1 or u32(72) != 0 or u32(24) > 2 or ro & 0x200:
        raise _Unsupported("unsupported revision or geometry")
    block = 1024 << u32(24)
    first = int(block == 1024)
    if u32(20) != first or u32(28) != u32(24) or u32(36) != u32(32):
        raise ValueError("inconsistent block geometry")
    if u32(32) != 8 * block:
        raise _Unsupported("nonstandard group size")
    # Even 1 KiB blocks fit into the low 32 bits for this partition.
    blocks, reserved, free = u32(4), u32(8), u32(12)
    if (any(raw[336:348]) or not first < blocks <= LIMIT // block
            or reserved > blocks or free > blocks):
        raise ValueError("block counts")
    groups = (blocks - first + u32(32) - 1) // u32(32)
    inode, count, per_group = u16(88), u32(0), u32(40)
    if (not 128 <= inode <= block or inode & (inode - 1) or not 0 < per_group <= 8 * block
            or per_group * inode % block or count != groups * per_group
            or not 11 <= u32(84) <= count or u32(16) > count):
        raise ValueError("inode geometry")
    wide = bool(incompat & 0x80)
    if (wide and u16(254) != 64) or (not wide and u16(254) not in (0, 32)):
        raise _Unsupported("descriptor size")
    if not any(raw[104:120]):
        raise ValueError("empty volume identifier")
    journal = bool(compat & 4)
    if incompat & 8 or u32(228) or any(raw[208:224]):
        raise _Unsupported("external journal")
    if (journal and not 0 < u32(224) <= count) or (
            not journal and (u32(224) or incompat & RECOVER)):
        raise ValueError("inconsistent journal")
    if compat & 0x200:
        raise _Unsupported("sparse_super2")
    reasons = []
    if blocks != LIMIT // block:
        reasons.append("volume does not fill the observed loop")
    if u16(58) != 1:
        reasons.append("filesystem state is not clean")
    if incompat & RECOVER:
        reasons.append("journal recovery indicated")
    if u32(232) or ro & 0x10000:
        reasons.append("orphan processing indicated")
    if u32(404):
        reasons.append("recorded filesystem errors")
    if not incompat & 0x40:
        reasons.append("extents not enabled")
    if compat & ~0x1e3c or incompat & ~0x3e3de or ro & ~0x1f57b:
        reasons.append("unrecognized features")
    masks = (compat, incompat & ~RECOVER, ro & ~0x10000)
    # Compare only stable geometry and identity across copies. Mount state,
    # recovery flags and counts of free blocks can legitimately differ.
    identity = (raw[104:120], masks, blocks, block, first, u32(32), count,
                per_group, inode, u16(254))
    result = dict(block_bytes=block, blocks=blocks, trailing_bytes=LIMIT - block * blocks,
                  groups=groups, inodes=count, inode_bytes=inode, inodes_per_group=per_group,
                  reserved_blocks=reserved, remount_ro_on_error=u16(60) == 2,
                  feature_masks=dict(compat=compat, incompat=incompat, ro_compat=ro),
                  internal_journal=journal, recovery_indicated=bool(incompat & RECOVER),
                  encryption_capable=bool(incompat & 0x10000), descriptors_64bit=wide,
                  metadata_checksum="matched" if checksummed else "absent",
                  archive_settings_match=(masks == ARCHIVE_MASKS and block == 4096
                                          and inode == 256 and per_group == 4064 and groups == 92
                                          and blocks == LIMIT // block and reserved == 89600
                                          and u16(60) == 2),
                  demo_geometry_match=(masks == DEMO_MASKS and block == 4096 and inode == 256
                                       and per_group == 368 and blocks == LIMIT // block and not reserved))
    return identity, result, reasons


def _read(read_at, pos):
    try:
        raw = read_at(pos, SIZE)
    except Exception:
        raise ValueError("unreadable header") from None
    if type(raw) is not bytes or len(raw) != SIZE:
        raise ValueError("short header")
    return raw


def inspect(read_at, *, primary_only=False):
    """Offsets are relative to p10. A detached header must be supplied at OFFSET."""
    result = dict(status="invalid", superblock_offset=OFFSET, secondary="not checked",
                  issues=[], hardware_ready=False, directory_policy_verified=False,
                  boot_compatibility_verified=False, filesystem_consistency_verified=False)
    try:
        key, attrs, issues = _header(_read(read_at, OFFSET), 0)
    except ValueError as exc:
        return dict(result, status="unsupported" if isinstance(exc, _Unsupported) else "invalid",
                    issues=[str(exc)])
    result.update(attrs)
    if not primary_only:
        spare = SPARES[attrs["block_bytes"]]
        result["secondary_offset"] = spare
        if attrs["groups"] < 2:
            issues.append("no second group")
        else:
            try:
                other, _, _ = _header(_read(read_at, spare), 1)
                if other != key:
                    raise ValueError("different identity or geometry")
                result["secondary"] = "matched"
            except ValueError as exc:
                result["secondary"] = "mismatch"
                issues.append("secondary header: " + str(exc))
    result.update(status="review" if issues else "primary only" if primary_only else "matched",
                  issues=issues)
    return result
