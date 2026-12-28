# Returning from an ARM32 startup check

Zero can run its startup checks as a subroutine inside a **synthetic QEMU caller**. The caller takes control again after a rejected argument, an invalid tree or one specific injected exception. A fresh successful check lets that same simulated CPU continue into the diskless reader. This exercises the boundary before the reader starts. Once the reader takes over, it has no path back to this caller.

The Kindle has no demonstrated way to provide the caller, release the required RAM, run Zero temporarily or recover stock firmware independently. **Do not flash these images.** The tested fallback destination is a previously validated Zero reader inside a fresh virtual machine. The physical Kindle and stock firmware are absent from this test.

## Reproduce

On macOS with the [AO5 emulator and build prerequisites](../qemu/README.md), run the synthetic tests from the Zero root. They generate a small AO5 tree and use an in-memory Linux resource listing.

```sh
python3 -m unittest -v qemu.test_return_map qemu.test_return_elf qemu.test_return_trial
```

To use the previously saved AO5 tree and its adjacent `iomem.txt`, run the following command. It prints only the test results, guest layout and build digests. Temporary linked images, private tree copies and RAM files are discarded.

```sh
python3 -m qemu.return_trial
```

The [readiness report](zero-readiness.json) includes the same test under `return_trial`. Missing capture or map evidence leaves it unrun. It cannot authorize a physical boot.

## What the caller owns

The [placement check](../qemu/return_map.py) validates the saved memory banks, kernel ranges, nested resources and device tree reservations. The trial builds separately for two locations inside the third simulated RAM bank. Each placement occupies 128 KiB. Both end before or at the RAM shelf. Neither intersects the labeled Linux kernel code and data. Linux can still use any of these pages for other purposes.

| Range relative to the linked base, end exclusive | Use |
| --- | --- |
| `0x00000–0x14000` | Caller, shared entry checks and constants, including linker gaps |
| `0x14000–0x18000` | Lower stack guard |
| `0x18000–0x1c000` | 16 KiB SVC stack |
| `0x1c000–0x20000` | Upper stack guard |

The two bases are `0x45800000` and `0x47fe0000`. The [ELF audit](../qemu/return_elf.py) checks entry, segments and section metadata. It accepts only a zero-fill stack as writable memory. The normal, injected and reader-continuation binaries have separate digests. The guards detect changes after execution. They do not enforce memory protection.

## Call and return

The [test caller](../qemu/return_probe.rs) runs in little-endian ARM SVC mode with interrupts masked and the test stack already available. It saves its frame on that stack before the shared [entry guard](../src/bin/entry_guard.S). A normal accepted call runs the reader's [handoff validator](../src/bin/entry_check.rs). Before returning, it restores the vector base and callee registers. The caller checks the stack pointer, register sentinels, CPSR control bits, VBAR and SCTLR. The supervisor checks the three results and final control flow.

| Case | Three results on one CPU | Final action |
| --- | --- | --- |
| Retry with valid arguments | 4, 0, 0 | Return to caller |
| Invalid tree magic | 4, 6, 6 | Return to caller |
| Wrong virtual timer interrupt | 4, 7, 7 | Return to caller |
| Injected undefined instruction | 4, 10, 0 | Return to caller |
| Injected fault followed by wrong timer | 4, 10, 7 | Decline reader startup |
| Injected fault followed by clean validation | 4, 10, 0 | Continue into Zero, read, sleep, wake and exit |

Every first call deliberately passes a bad argument. The middle call uses the DT-only machine number. The last uses zero. The special exception path requires the exact link address after the injected instruction and saved ARM SVC state. The handler restores the known single caller frame. An unexpected exception, panic or lost context fails the test. The procedure cannot unwind arbitrary Rust code or recover from a hang, corrupted stack or inaccessible vector table.

## Evidence and limits

For isolated calls the [supervisor](../qemu/return_trial.py) requires a paused diskless VM before launch and a positive return marker before its deadline. It compares the loaded guest bytes and tree against their originals. Before and after execution it compares the entire caller window outside the stack, the full 512 KiB DTB slot and the range `[0x40008000, 0x41480df8)` spanning the captured kernel code and data. The bottom 1 KiB of stack must keep its original pattern and the top must show use. Changes restored between snapshots and writes outside those windows may go undetected.

Each placement has an independent positive tracing control that performs one modeled UART read from the QEMU harness. All five isolated cases require zero modeled MMIO events and no resets. The separate continuation case loads the standard RAM shelf reader at its original address inside QEMU. It checks the caller's saved return codes, the reader's terminal fault slot, the ordered serial milestones and a live trace with zero MMC activity. The stock Linux overlap remains for this full reader. The simulator supplies the CPU, memory ownership and initial execution environment throughout.
