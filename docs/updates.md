# Kindle software updates and Zero

Amazon says Kindle software updates [download and install automatically over wireless](https://digprjsurvey.amazon.com/csad/help/node/GKMQC26VQQMM8XSW?theme=light).

**Zero running inside Kindle OS.** The stock operating system still controls
updates. Opening a reader, closing it or disconnecting Wi-Fi tells us
nothing about whether an update has already downloaded. Save progress
regularly and allow for an unexpected restart.

**Standalone Zero.** An independent OS would need its own update policy.
A working network driver alone would not run Amazon’s update services.
When Kindle OS next starts, its updater could resume a pending update.
We haven't checked this Kindle for pending updates.

The [5.20.3 package inventory](hardware.md#firmware-extraction-25-december-2026)
includes a kernel and initramfs in `boot.img`, the main filesystem and
other firmware. An update could replace a customized boot image. The
inventory does not establish which components a particular update will
write on the owner’s 5.20.3.0.2 build.

Back up personal books, annotations and reading progress off-device.
After any update, record the new version and build, confirm normal
startup and recheck compatibility against fresh evidence before testing
Zero. Treat earlier image hashes and recovery assumptions as specific
to the previous build.
