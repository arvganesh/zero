# Could a microkernel replace Linux on Amaro?

**Yes for some Linux workloads. I found no documented drop-in replacement for this board.** The closest design is HongMeng. The most relevant ARM32 experiment for Zero is L4Linux. Keep the GPL Linux build for the first working reader.

A drop-in replacement here has to pass three separate tests. First it must run our static ARMv7 musl executable, including Linux process, file, memory, futex and evdev behavior. Second it must support the vendor drivers and their dependencies, including device-specific framebuffer ioctls. Third it must initialize this board's clocks, power domains, DMA, interrupt controller and panel. Success at one level leaves the next unproven.

| Project | What is compatible | Consequence for Zero |
|---|---|---|
| HongMeng (HM) | Its designers explicitly target the Linux API and binary interface. They describe a Linux-derived driver container for reusing existing drivers. [OSDI paper, especially §5.2](https://www.usenix.org/system/files/osdi24-chen-haibo.pdf). | Closest architectural match. The paper does not establish access to a buildable Amaro port, a matching ARM32 runtime or support for these particular vendor modules. |
| L4Linux on L4Re | A modified Linux kernel runs as a service above L4. The project explicitly lists ARM32 and Linux application binary compatibility. [Overview](https://l4linux.org/overview.shtml) and [platform status](https://l4linux.org/status.shtml). | Best starting point for running the same Linux userspace above a microkernel. Linux remains part of the system. Integrating the vendor patches, interrupt delivery and DMA ownership is a distinct port. |
| Fuchsia with Starnix | Starnix implements the Linux userspace interface on Fuchsia for existing programs. [Starnix architecture](https://fuchsia.dev/fuchsia-src/concepts/starnix). | Useful model for syscall compatibility. This does not establish an ARMhf build for our board or a loader for the vendor's kernel modules. |
| seL4 with a VMM | A virtual machine monitor hosts Linux. Its library includes AArch32 support. [CAmkES VMM](https://docs.sel4.systems/projects/camkes-vm/) and [VM library](https://docs.sel4.systems/projects/virtualization/docs/libsel4vm.html). | Relevant for isolating a Linux guest. The architecture still needs Linux and a platform port with suitable virtualization and device support. |
| Genode DDE | Genode describes a staged process for reusing selected Linux driver sources, starting from a working minimal Linux configuration. [Genode driver environment](https://www.genode.org/documentation/release-notes/24.05). | A possible path to moving individual drivers into isolated components. Each port needs its own integration and validation. |

## Recommendation

Use the [diskless guest](../linux/virt/README.md) as a repeatable comparison workload. The vendor-configured kernel already demonstrates the difference between CPU and board compatibility. It reached ARM Linux in QEMU but faulted in the MediaTek crash-dump initialization. The same GPL release works on the same CPU model with a configuration targeting the virtual board.

If isolation becomes a requirement, first evaluate L4Linux on a supported ARM32 target. Run the unchanged static renderer, compare all eight signatures and exercise the reader failure test. Then measure startup, resident memory, input-to-visible-frame latency and idle CPU time with equivalent display backends. Budget a separate driver project only after establishing a demonstrable isolation or maintenance benefit. None of these projects establishes that changing the kernel architecture alone speeds up a physical E Ink refresh.
