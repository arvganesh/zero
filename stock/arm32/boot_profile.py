"""Compare two in-memory AO5 boot areas with the published 5.20.3 layout.

Only the component ranges in docs/hardware.md have reference fingerprints.
The device-specific prefix gets a fill check only. No contents, identifiers
or input digests are returned, even when a component differs.
"""
import hashlib

from . import amaro_reference


SIZE = 4 << 20
PREFIX = 16_504
FIT = 0x080000
TEE = 0x180000
# Published quickboot.img from the archive, not a fingerprint of boot1.
QUICKBOOT = (213_197, "dd2d74289f38a0ccf3c99fa7487a945948abfaccd2e0c174fcd3918715d1dcae")


def _fill(data, start, end):
    if data.count(0, start, end) == end - start:
        return "all-00"
    if data.count(255, start, end) == end - start:
        return "all-ff"
    return "other"


def _component(image, offset, reference):
    size, expected = reference
    end = offset + size
    if hashlib.sha256(memoryview(image)[offset:end]).hexdigest() == expected:
        return "matched"
    return "missing" if _fill(image, offset, end) != "other" else "different"


def inspect(boot0: bytes, boot1: bytes) -> dict:
    """Check placement in one pair independently of receipts or a second pair."""
    if any(type(image) is not bytes or len(image) != SIZE for image in (boot0, boot1)):
        raise ValueError("Expected two complete 4 MiB boot areas")
    bl2 = amaro_reference.INPUTS["bl2.img"]
    loader = amaro_reference.INPUTS["u-boot.bin"]
    tee = amaro_reference.INPUTS["tee.img"]
    if any(type(size) is not int or not 0 < size <= limit for (size, _), limit in (
            (bl2, FIT), (loader, TEE - FIT), (tee, SIZE - TEE), (QUICKBOOT, SIZE - FIT))):
        raise ValueError("Invalid archive component bounds")

    components = dict(bl2=_component(boot0, 0, bl2),
                      u_boot=_component(boot0, FIT, loader),
                      tee=_component(boot0, TEE, tee),
                      quickboot=_component(boot1, FIT, QUICKBOOT))
    gaps = ((bl2[0], FIT), (FIT + loader[0], TEE), (TEE + tee[0], SIZE))
    padded = all(boot0.count(0, start, end) == end - start for start, end in gaps)
    prefix = _fill(boot1, 0, PREFIX)
    # Both areas have a distinct archived component at this same offset.
    # Checking these two in reverse avoids interpreting the boot1 prefix.
    reversed_pair = (components["u_boot"] != "matched" and components["quickboot"] != "matched"
                     and _component(boot0, FIT, QUICKBOOT) == "matched"
                     and _component(boot1, FIT, loader) == "matched")
    warnings = []
    if reversed_pair:
        warnings.append("Boot areas appear reversed")
    for key, label in (("bl2", "BL2"), ("u_boot", "U-Boot"), ("tee", "TEE"), ("quickboot", "QuickBoot")):
        if components[key] == "missing":
            warnings.append(label + " range is blank")
        elif components[key] != "matched":
            warnings.append(label + " differs from the archive")
    if not padded:
        warnings.append("Unexpected boot0 padding")
    if prefix != "other":
        warnings.append("Boot1 prefix is blank")
    return dict(status="review" if warnings else "matched", reference="5.20.3",
                components=components, boot0_padding="all-00" if padded else "unexpected",
                boot1_prefix=prefix, boot_pair_reversed=reversed_pair, warnings=warnings,
                firmware_version_verified=False, payload_validity_verified=False,
                recovery="unverified", hardware_ready=False)
