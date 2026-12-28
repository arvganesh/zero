"""Compare two local PW7 backup sets, including boot0 and boot1.

Read-only. Supply the two user-area directories and the two parents of
boot0-backup and boot1-backup. A byte match cannot establish capture
independence, payload validity, native boot or recovery.
"""
import argparse
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import sys

from . import backup_audit as boot, boot_profile, compare_backup, private_file

NAMES = ("boot0", "boot1")


def _images(stack, root, identities):
    data, warnings = [], []
    for name, (digest, identity) in zip(NAMES, boot.retained_pair(stack, root), strict=True):
        if identity in identities:
            raise ValueError("Reused boot image")
        identities.add(identity)
        path = root / (name + "-backup") / (name + ".img")
        read = stack.enter_context(private_file.open_checked(path, exact_size=boot.SIZE))
        image = read(0, boot.SIZE)
        if hashlib.sha256(image).hexdigest() != digest:
            raise ValueError("Boot image changed")
        if image[0] in (0, 255) and image.count(image[0]) == boot.SIZE:
            warnings.append(f"{name} contains only {image[0]:02x} bytes")
        data.append(image)
    profile = boot_profile.inspect(*data)
    return data, warnings + profile["warnings"], profile


def inspect_boot(root):
    """Check one private, receipt-backed pair without needing a second capture."""
    try:
        with ExitStack() as stack:
            _, warnings, profile = _images(stack, Path(root), set())
        return dict(profile, warnings=warnings, receipts="both matched",
                    verified_backup_bytes=0, independent_readback_verified=False)
    except boot.ERRORS:
        return dict(status="unverified", receipts="unverified", verified_backup_bytes=0,
                    recovery="unverified", hardware_ready=False, independent_readback_verified=False,
                    error="Check the private boot pair and receipts")


def check(before, before_boot, readback, readback_boot, *, compact=False):
    """Discard every tentative finding if any evidence fails, including at close."""
    try:
        with ExitStack() as stack:
            identities = set()
            left, original, first = _images(stack, Path(before_boot), identities)
            right, returned, second = _images(stack, Path(readback_boot), identities)
            changed = [name for name, a, b in zip(NAMES, left, right, strict=True) if a != b]
            swapped = left == right[::-1]
            user = compare_backup._compare(Path(before), Path(readback), compact=compact)
            changed.extend(user["different_regions"])
            warnings = user["content_warnings"]
            warnings["before"].extend(original)
            warnings["readback"].extend(returned)
        result = dict(comparison="different" if changed else "matched",
                      compared_bytes=user["compared_bytes"] + 2 * boot.SIZE,
                      user_area_bytes=user["compared_bytes"], boot_area_bytes=2 * boot.SIZE,
                      complete_user_area=not compact, different_regions=changed,
                      boot_profiles=dict(before=first, readback=second),
                      boot_pair_reversed=swapped, content_warnings=warnings,
                      gpt=user["gpt"], receipts="all checked",
                      known_fixture_detected=user["known_fixture_detected"],
                      review_required=bool(compact or changed or any(warnings.values())))
    except boot.ERRORS:
        result = dict(comparison="unverified", compared_bytes=0, boot_area_bytes=0,
                      user_area_bytes=0, complete_user_area=False, different_regions=None,
                      boot_profiles=None, boot_pair_reversed=None, content_warnings=None, review_required=True,
                      error="Check both private boot pairs, user bundles, GPTs and receipts")
    return dict(result, scope="boot0-boot1-and-" + ("head-p1-p2-tail" if compact else "user-area"),
                origin="unverified", independent_readback_verified=False,
                payload_validity_verified=False, recovery="unverified", hardware_ready=False)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(1, "Expected four local bundle paths or --inspect-boot DIR. See --help.\n")


def exit_code(result):
    if result["comparison"] == "matched":
        return 3 if result["review_required"] else 0
    return {"different": 2, "unverified": 1}[result["comparison"]]


def main():
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--inspect-boot", type=Path, help="Check just one retained boot pair")
    for side in ("before", "readback"):
        parser.add_argument("--" + side, type=Path, help="User-area bundle")
        parser.add_argument("--" + side + "-boot", type=Path,
                            help="Parent of both private boot bundles")
    parser.add_argument("--compact", action="store_true", help="Only head, p1, p2, tail and both boot areas")
    args = parser.parse_args()
    options = vars(args)
    root = options.pop("inspect_boot")
    if root is not None:
        if any(options.values()):
            parser.error("Mixed modes")
        result = inspect_boot(root)
        print(json.dumps(result, indent=2))
        return {"matched": 0, "review": 3, "unverified": 1}[result["status"]]
    if None in options.values():
        parser.error("Missing paths")
    result = check(**options)
    print(json.dumps(result, indent=2))
    return exit_code(result)


if __name__ == "__main__":
    sys.exit(main())
