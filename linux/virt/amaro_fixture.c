// SPDX-License-Identifier: GPL-2.0-only
/* QEMU-only ABI peer. No MMIO, panel timing, PMIC or waveform model. */
#include <linux/fb.h>
#include <linux/hwtcon_ioctl_cmd.h>
#include <linux/input/mt.h>
#include <linux/miscdevice.h>
#include <linux/of.h>
#include <linux/vmalloc.h>

#define WIDTH 1272
#define HEIGHT 1696
#define STRIDE 1280
static u8 *fb, *panel;
static struct input_dev *touch;
static struct mxcfb_update_data pending;
static u32 completed;
static DEFINE_MUTEX(lock);
static bool fail_wait;
static bool closed;

static ssize_t hall_detect_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%d\n", READ_ONCE(closed));
}
static DEVICE_ATTR_RO(hall_detect);
static struct attribute *hall_attrs[] = { &dev_attr_hall_detect.attr, NULL };
ATTRIBUTE_GROUPS(hall);

static int __init inject_timeout(char *arg)
{
	fail_wait = true;
	return 1;
}
__setup("zero.fail_wait", inject_timeout);

static long mock_ioctl(struct file *file, unsigned int op, unsigned long arg)
{
	void __user *p = (void __user *)arg;
	struct fb_var_screeninfo var = {
		.xres = WIDTH, .xres_virtual = STRIDE, .yres = HEIGHT,
		.yres_virtual = HEIGHT, .bits_per_pixel = 8, .grayscale = 1,
	};
	struct fb_fix_screeninfo fix = {
		.id = "hwtcon_v2", .line_length = STRIDE, .smem_len = HEIGHT * STRIDE,
		.visual = FB_VISUAL_MONO10,
	};
	struct mxcfb_update_data u;
	struct mxcfb_update_marker_data marker;
	struct mxcfb_rect r;
	int y;

	switch (op) {
	case FBIOGET_VSCREENINFO:
		return copy_to_user(p, &var, sizeof(var)) ? -EFAULT : 0;
	case FBIOGET_FSCREENINFO:
		return copy_to_user(p, &fix, sizeof(fix)) ? -EFAULT : 0;
	case MXCFB_SEND_UPDATE:
		if (copy_from_user(&u, p, sizeof(u)))
			return -EFAULT;
		r = u.update_region;
		if (pending.update_marker || !u.update_marker || u.update_marker != completed + 1 ||
		    !r.width || !r.height || r.width > WIDTH || r.height > HEIGHT ||
		    r.left > WIDTH - r.width || r.top > HEIGHT - r.height ||
		    ((r.top | r.left | r.width | r.height) & 7) ||
		    u.temp != TEMP_USE_AMBIENT || u.flags || u.update_mode > 1 ||
		    (u.update_mode && (r.width != WIDTH || r.height != HEIGHT ||
				       u.waveform_mode != WAVEFORM_MODE_GC16)) ||
		    (!u.update_mode && (!completed || u.waveform_mode != WAVEFORM_MODE_GL16)))
			return -EINVAL;
		pending = u;
		return 0;
	case MXCFB_WAIT_FOR_UPDATE_COMPLETE:
		if (copy_from_user(&marker, p, sizeof(marker)))
			return -EFAULT;
		if (!pending.update_marker || pending.update_marker != marker.update_marker)
			return -EINVAL;
		if (fail_wait && completed == 1)
			return -ETIMEDOUT;
		r = pending.update_region;
		for (y = 0; y < HEIGHT; y++) {
			if (memchr_inv(fb + y * STRIDE + WIDTH, 0, STRIDE - WIDTH))
				return -EOVERFLOW;
			if (y >= r.top && y < r.top + r.height)
				memcpy(panel + y * WIDTH + r.left, fb + y * STRIDE + r.left, r.width);
		}
		completed = pending.update_marker;
		pending.update_marker = 0;
		return 0;
	default:
		return -ENOTTY;
	}
}

static long serial_ioctl(struct file *file, unsigned int op, unsigned long arg)
{
	long ret;

	mutex_lock(&lock);
	ret = mock_ioctl(file, op, arg);
	mutex_unlock(&lock);
	return ret;
}

static int mock_map(struct file *file, struct vm_area_struct *vma)
{
	if (vma->vm_pgoff || vma->vm_end - vma->vm_start != PAGE_ALIGN(HEIGHT * STRIDE))
		return -EINVAL;
	return remap_vmalloc_range(vma, fb, 0);
}

static ssize_t scanout(struct file *file, char __user *buf, size_t n, loff_t *pos)
{
	return simple_read_from_buffer(buf, n, pos, panel, WIDTH * HEIGHT);
}

/* QMP tablet/keyboard events are replayed through the real kernel input core. */
static ssize_t inject(struct file *file, const char __user *buf, size_t n, loff_t *pos)
{
	u32 e[3];
	char *env[] = { NULL, NULL };

	if (n != sizeof(e) || copy_from_user(e, buf, n))
		return -EINVAL;
	switch (e[0]) {
	case 0:
		input_mt_slot(touch, 0);
		input_mt_report_slot_state(touch, MT_TOOL_FINGER, true);
		input_report_abs(touch, ABS_MT_POSITION_X, e[1]);
		input_report_abs(touch, ABS_MT_POSITION_Y, e[2]);
		input_sync(touch);
		input_mt_report_slot_state(touch, MT_TOOL_FINGER, false);
		break;
	case 1:
		WRITE_ONCE(closed, e[1] != 0);
		env[0] = e[1] ? "HALLSENSOR=closed" : "HALLSENSOR=opened";
		kobject_uevent_env(&touch->dev.parent->kobj,
				   e[1] ? KOBJ_ONLINE : KOBJ_OFFLINE, env);
		break;
	case 2:
		input_report_key(touch, KEY_POWER, 1);
		input_sync(touch);
		input_report_key(touch, KEY_POWER, 0);
		break;
	default:
		return -EINVAL;
	}
	input_sync(touch);
	return n;
}

static const struct file_operations ops = {
	.unlocked_ioctl = serial_ioctl, .mmap = mock_map, .read = scanout,
	.write = inject, .llseek = default_llseek,
};
static struct miscdevice mock = {
	.minor = MISC_DYNAMIC_MINOR, .name = "zero_epd", .fops = &ops, .groups = hall_groups,
};

static int __init mock_init(void)
{
	int err;

	static_assert(sizeof(struct fb_fix_screeninfo) == 68);
	static_assert(sizeof(struct fb_var_screeninfo) == 160);
	static_assert(MXCFB_SEND_UPDATE == 0x4060462e);
	static_assert(MXCFB_WAIT_FOR_UPDATE_COMPLETE == 0xc008462f);
	if (!of_machine_is_compatible("linux,dummy-virt"))
		return -ENODEV;
	fb = vmalloc_user(STRIDE * HEIGHT);
	panel = vzalloc(WIDTH * HEIGHT);
	touch = input_allocate_device();
	if (!fb || !panel || !touch)
		return -ENOMEM;
	err = misc_register(&mock);
	if (err)
		return err;
	device_init_wakeup(mock.this_device, true);
	touch->name = "fts_ts";
	touch->dev.parent = mock.this_device;
	input_set_abs_params(touch, ABS_MT_POSITION_X, 0, WIDTH - 1, 0, 0);
	input_set_abs_params(touch, ABS_MT_POSITION_Y, 0, HEIGHT - 1, 0, 0);
	input_set_capability(touch, EV_KEY, KEY_POWER);
	err = input_mt_init_slots(touch, 2, INPUT_MT_DIRECT);
	return err ? err : input_register_device(touch);
}
late_initcall(mock_init);
