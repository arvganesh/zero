# Zero boot selector

Run from InkLab with Python 3, qemu-system-arm and Rust's armv7a-none-eabi target installed.

```sh
python3 qemu/selector/run.py
```

Press **1** or **Enter** for Kindle OS, or **2** for a single Zero trial.
Other keys leave the five-second default unchanged. The serial menu stays
static to avoid repeated redraws. The simulation exits after printing readiness.

The ARM guest runs on QEMU virt with a Cortex-A15. Its simulated Zero entry
accepts a pointer to two C-layout u32 fields (version 1, trial 1). Both
targets are stubs. No Kindle image, physical display, storage or USB is used.

Exercise both recovery paths and the full test suite with

```sh
python3 qemu/selector/run.py --key 2 --fault fail
python3 qemu/selector/run.py --key 2 --fault hang
python3 -m unittest discover -s qemu/selector -v
```

An explicit failure returns directly to the Kindle OS stub. For a hang,
the Python host stops the VM after two seconds and launches a fresh guest
that skips the menu and selects Kindle OS. This watchdog depends on the
host process remaining alive. No selection persists across launches.
