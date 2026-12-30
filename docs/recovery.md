# Zero recovery on the PW7

**Go** for offline simulation and optional apps launched after normal startup.
**No-go** for another experiment that can prevent this Kindle from booting.
The r16 test demonstrated restoration from a running Kindle OS. Independent
recovery with a damaged p1 remains unverified.

## What can still run?

| Failure or observation | Available route | Decision |
| --- | --- | --- |
| Zero's menu has no touch or display | A working supervisor can time out to stock. This is a design target. | Require explicit opt-in each boot. Simulate missing inputs, a hung menu and a crashed supervisor separately. A stuck supervisor cannot enforce its own deadline. |
| Stock Home and Library work | The reviewed CheckRestore flow ran once with a working launcher, root and a recognized p1. | Preserve evidence. Confirm the current build and state before any new review. Never retry an old trigger. |
| Only USB file transfer works | MTP exposes user files. No console or independent restore environment was established through it. | Preserve reports and partial results. Copying an image to user storage alone cannot restore p1. |
| Kernel or initramfs fails before Home | The examined stock boot image contains both Linux and the initramfs with `/init` linked to `recovery-util`. [Boot evidence](../qemu/recovery.md#the-recovery-menu-seen-at-startup) | Neither this menu nor CheckRestore is an independent fallback. Seek model-specific service support. |
| Interrupted p1 write or unknown readback | CheckRestore accepts only a complete read matching the exact stock or wrapper digest. In-process rollback depends on the writer surviving. | Keep power stable and preserve all evidence. Stop further writes and avoid rebooting a still-running system. A partial result cannot establish partition state. |
| Firmware changed since backup | A matching old hash identifies historical bytes. Compatibility with the current system is unknown. | Retire stale pins from use, preserve the old evidence and establish a new baseline for the exact build. Never assume downgrade compatibility. |

## Evidence from r16

The recorded [PW7 build](hardware.md) was 5.20.3.0.2 (5005950001). The
wrapper marker appeared at 0.504072 seconds in the complete kernel log.
The later CheckRestore summary recorded a matching wrapper before restoration,
`outcome=restore_ok`, `final_p1_state=stock` and `reboot_requested=no`.
These observations establish the state at readback only. A subsequent cold
boot into restored stock has not been confirmed here.

| Local evidence, 13,631,488 bytes per image | SHA-256 |
| --- | --- |
| Flash pre-image, saved original and restore readback, also compared byte-for-byte | `28439a6812ad09624ed53b1cc0ba2252ab5d0fe3f91cac75e1183335be25ae27` |
| CheckRestore pre-image, the r16 wrapper | `e1a367d72d721356f5995cd679e34aad949690bcea87ac71b43abf1e283876aa` |

The private records are under `r16-flash/results.0stTFW` and
`r16-checkrestore/results.kO4CA8` in a temporary host directory. The
relevant kit rule is in `agent-workspace/p1-astra-kit/patched-kit/README.md`
under the CheckRestore pre-image limitation. Keep private captures out of
source archives.

## Ordinary Amazon support procedures

- For an ordinary freeze with no write or update underway and no suspect p1, Amazon documents holding power for 40 seconds and releasing it. [Restart](https://digprjsurvey.amazon.com/csad/help/node/G9WDGDTCSDQMSU7Z?searchNodes=GDRLC59WEFZTBPU7&theme=light)
- A factory reset removes personal data, downloads and unsynced content and deregisters the reader. [Factory reset](https://digprjsurvey.amazon.com/csad/help/node/G4EWAYLEKM2UGFAC)
- The documented manual update requires a model-specific package and working Home and Settings after USB transfer. Wireless updates can happen automatically. [Manual update](https://digprjsurvey.amazon.com/csad/help/node/GFAE5G5UGCYA25DW) · [Update catalog](https://digprjsurvey.amazon.com/csad/help/node/GKMQC26VQQMM8XSW?theme=light)

None of these instructions establishes a way to repair an unbootable p1.

## Evidence needed before reconsidering

1. Verify two durable private copies of the original, hashes, build record and receipts, with one offline. Back up personal files separately. Temporary folders can disappear.
2. In disposable emulation, test losing power at each update step, corrupt state, missing input and a frozen menu. Verify return to stock on a fresh boot without relying on a host snapshot rewind.
3. Obtain a supported recovery procedure for this exact model that starts independently of p1. Require evidence on a matching spare that it can restore compatible stock, verify the result and reach Home from a cold start without the original OS. Do not damage the working Kindle to test this.

Keep boot areas, preloader, U-Boot, TEE, GPT, p8 and anti-rollback unchanged.
No automatic reboot or unreviewed flash is authorized by this checklist.
