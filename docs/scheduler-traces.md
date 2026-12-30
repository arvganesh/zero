# Zero scheduler traces

The ARM32 scheduler owns the virtual timer after the boot self-test leaves it disabled. A ready reader running alone needs no timer. A device wait, sleep, competing task or service budget can still arm a deadline. CNTV_CTL changes only when enabling or disabling the timer. An active deadline still updates CNTV_CVAL, even when the timer is already enabled.

Each waiting driver retains its validated interrupt lines. The panel's LUT release and frame completion share a GIC distributor bank, so both lines can be enabled or disabled in one write. A single barrier in the driver acknowledgement path orders touch DMA cleanup on completion and timeout.

## Local checks

Use the repository root on a Mac with the [AO5 QEMU build](../qemu/README.md), cached Cargo dependencies, Rust targets and `dtc`. These checks use generated data.

```sh
export CARGO_NET_OFFLINE=true ZERO_SYNTHETIC_DTB=1
export CARGO_TARGET_DIR="$(mktemp -d)"
python3 -m unittest qemu.test_scheduler qemu.test_ram_guest \
  qemu.test_power.PowerTests.test_cover_close_before_queued_tap \
  qemu.test_power.PowerTests.test_taps_queued_behind_closed_redraw \
  qemu.test_power.PowerTests.test_failed_wake_drain_preserves_uart \
  qemu.test_power.PowerTests.test_idle_deadline
```

## Diskless page turns

Boot the synthetic shelf, open the book, turn from page 1 to 5 and back, then quit. Counts include the boot self-test. The comparison holds the rest of the kernel, reader and font atlas fixed and changes only `scheduler.rs`, `touch.rs` and `irq32.rs`.

| QEMU event | Before | After |
| --- | ---: | ---: |
| Timer control writes | 1,209 | 84 |
| Timer compare writes | 1,207 | 217 |
| GIC distributor writes | 173 | 133 |
| IRQ acknowledgements | 53 | 53 |
| End-of-interrupt writes | 53 | 53 |

The 87.5% reduction counts writes to the two timer registers. Display latency and physical battery life cannot be inferred from these counts. In the same comparison the diskless ELF's loadable segments used 504 fewer bytes, including 440 bytes of executable code. Alignment kept the overall file size unchanged.

Run this snippet in the same shell on each checkout. It uses the synthetic guest helper and its generated device tree.

```sh
python3 - <<'PY'
from collections import Counter
import re, struct, unittest
from qemu.test_ram_guest import RamGuest, ram_shelf, records

class Turns(RamGuest):
    def test_trace(self):
        data = records()
        # Use five pages per layout, retaining the fixture's cover strips.
        data[3:6] = [(0, struct.pack("<4H", n, n, n, 0) +
                     f"Synthetic page {n} for deterministic timer checks.".encode() + b"\0\0")
                     for n in range(1, 6)] * 3
        for index, values in [(0, [len(data)]), (1, [5, 5, 5])]:
            record = bytearray(data[index][1])
            struct.pack_into("<" + "H" * len(values), record, 12, *values)
            data[index] = 0, record
        trace = self.root / "turns"
        self.args = self.args + [
            "-icount", "shift=0,sleep=off",
            "-trace", "enable=gicv3_icc_iar1_read",
            "-trace", "enable=gicv3_icc_eoir_write",
            "-trace", "enable=gicv3_dist_write",
            "-trace", "enable=arm_gt_*,file=" + str(trace).replace(",", ",,")]
        log = self.guest(ram_shelf.pack(data), keys=b"rnnnnppppq")
        pages = re.findall(rb"ROOM Read page=(\d+) ", log)
        self.assertEqual(list(map(int, pages)), [1, 2, 3, 4, 5, 4, 3, 2, 1])
        counts = Counter(line.split()[0] for line in trace.read_text().splitlines())
        for event in ("arm_gt_ctl_write", "arm_gt_cval_write", "gicv3_dist_write",
                      "gicv3_icc_iar1_read", "gicv3_icc_eoir_write"):
            print(event, counts[event])

suite = unittest.TestSuite([Turns("test_trace")])
raise SystemExit(not unittest.TextTestRunner().run(suite).wasSuccessful())
PY
```

## Mixed input and cover priority

The emulator gives UART priority when both UART and touch interrupts are pending. In a stress run, ten queued navigation bytes could delay four taps until the bytes drained. Both sources delivered all page turns. A trial granting two pending touch reports priority after each byte let a full tap through sooner. It also allowed a tap queued **after** a cover close to turn an extra page before standby in all four trials. Zero keeps the original interrupt ordering.

The cover-close regression test opens page 1, requests page 2 and waits for its two writeback interrupts. It then queues a cover close followed by a tap during the simulated refresh. The expected sequence is page 2, standby, then resume after opening the cover. An intervening page 3 is a failure.
