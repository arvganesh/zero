"""Enable wake-capable VirtIO input on QEMU's ARM virt board only."""
from pathlib import Path
import sys


def patch(src):
    idle = src / "drivers/cpuidle"
    driver = idle / "virt-idle.c"
    payload = Path(__file__).with_name("virt-idle.c").read_bytes()
    if not driver.exists() or driver.read_bytes() != payload:
        driver.write_bytes(payload)
    makefile = idle / "Makefile"
    if "virt-idle.o" not in makefile.read_text():
        with makefile.open("a") as f:
            f.write("\nifeq ($(CONFIG_ARCH_VIRT)$(CONFIG_ARM)$(CONFIG_SUSPEND),yyy)\n"
                    "obj-$(CONFIG_CPU_IDLE) += virt-idle.o\nendif\n")
    # QEMU advertises EV_REP input, but its HID status queue only handles
    # LEDs. Keep software repeat in Linux without sending repeat settings
    # back to the host on every resume.
    keyboard = src / "drivers/virtio/virtio_input.c"
    data = keyboard.read_text()
    if "type == EV_REP && of_machine_is_compatible" not in data:
        marker = "if (vi->idev->mt && type == EV_MSC && code == MSC_TIMESTAMP)"
        if data.count(marker) != 1:
            raise ValueError("unknown virtinput status callback")
        data = data.replace("#include <linux/input.h>", "#include <linux/input.h>\n#include <linux/of.h>")
        keyboard.write_text(data.replace(marker,
            'if (type == EV_REP && of_machine_is_compatible("linux,dummy-virt"))\n'
            '\t\treturn 0;\n\t' + marker))
    path = src / "drivers/virtio/virtio_mmio.c"
    text = path.read_text()
    if "zero_input_wake" in text:
        return
    edits = [
        ("#include <linux/virtio_ring.h>", """#include <linux/virtio_ring.h>
#include <linux/of.h>
#include <linux/pm_wakeirq.h>
#include <uapi/linux/virtio_ids.h>

/* QEMU virt does not label input MMIO nodes with wakeup-source.
 * Leave firmware-described wake sources and other machines untouched. */
static bool zero_input_wake(struct virtio_device *vdev)
{
	return IS_ENABLED(CONFIG_PM_SLEEP) &&
		vdev->id.device == VIRTIO_ID_INPUT &&
		of_machine_is_compatible("linux,dummy-virt") &&
		!of_property_read_bool(vdev->dev.parent->of_node, "wakeup-source");
}"""),
        ("if (likely(status & VIRTIO_MMIO_INT_VRING)) {", """if (likely(status & VIRTIO_MMIO_INT_VRING)) {
		/* Account for input arriving during the userspace sleep handshake. */
		if (device_may_wakeup(&vm_dev->vdev.dev))
			pm_wakeup_event(&vm_dev->vdev.dev, 100);"""),
        ("free_irq(platform_get_irq(vm_dev->pdev, 0), vm_dev);", """if (zero_input_wake(vdev)) {
		dev_pm_clear_wake_irq(&vdev->dev);
		device_init_wakeup(&vdev->dev, false);
	}
	free_irq(platform_get_irq(vm_dev->pdev, 0), vm_dev);"""),
        ("for (i = 0; i < nvqs; ++i) {", """if (zero_input_wake(vdev)) {
		err = device_init_wakeup(&vdev->dev, true);
		if (!err)
			err = dev_pm_set_wake_irq(&vdev->dev, irq);
		if (err) {
			device_init_wakeup(&vdev->dev, false);
			dev_warn(&vdev->dev, "input wake unavailable: %d\\n", err);
		} else {
			dev_info(&vdev->dev, "input wake IRQ %d\\n", irq);
		}
	}

	for (i = 0; i < nvqs; ++i) {"""),
    ]
    for before, after in edits:
        if text.count(before) != 1:
            raise ValueError(f"unexpected VirtIO source near {before}")
        text = text.replace(before, after)
    path.write_text(text)


if __name__ == "__main__":
    patch(Path(sys.argv[1]))
