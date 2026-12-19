// SPDX-License-Identifier: GPL-2.0-only
/* Snapshot the stock watchdog and switch it to reset mode during handoff.
 * Userspace owns the watchdog fd and verifies the timeout separately.
 * MODE definitions follow drivers/watchdog/mtk_wdt.c, originally
 * Copyright (C) 2014 Matthias Brugger, GPL-2.0-or-later.
 */
#include <linux/capability.h>
#include <linux/device.h>
#include <linux/err.h>
#include <linux/file.h>
#include <linux/fs.h>
#include <linux/init.h>
#include <linux/io.h>
#include <linux/module.h>
#include <linux/of_address.h>
#include <linux/of_platform.h>
#include <linux/platform_device.h>
#include "mode.h"

static struct platform_device *controller;
static struct device *watchdog;
static void __iomem *base;
static bool initialized, attempted;

static bool bound_driver(void)
{
	return watchdog && device_is_registered(watchdog) && controller->dev.driver &&
		!strcmp(controller->dev.driver->name, "mtk-wdt");
}

static int snapshot_get(char *buf, const struct kernel_param *kp)
{
	u32 mode, length;
	int result = -ENODEV;
	if (!initialized)
		return result;
	device_lock(&controller->dev);
	if (bound_driver()) {
		mode = readl(base);
		length = readl(base + 4);
		result = scnprintf(buf, 256,
			"A6WD1 mode=%08x length=%08x seconds=%u major=%u minor=%u control_attempted=%u handoff_ready=0\n",
			mode, length, (length >> 11) & 31,
			MAJOR(watchdog->devt), MINOR(watchdog->devt), attempted);
	}
	device_unlock(&controller->dev);
	return result;
}

static int reset_fd_set(const char *value, const struct kernel_param *kp)
{
	struct file *file;
	u32 mode, next, actual;
	int fd, result = -EPERM;
	if (!initialized || !capable(CAP_SYS_BOOT) || attempted)
		return -EPERM;
	if (kstrtoint(value, 10, &fd) || fd < 0 || fd > 65535)
		return -EINVAL;
	file = fget(fd);
	if (!file)
		return -EBADF;
	if (!S_ISCHR(file_inode(file)->i_mode) || !(file->f_mode & FMODE_WRITE) ||
	    file_inode(file)->i_rdev != watchdog->devt)
		goto out_file;
	device_lock(&controller->dev);
	if (!bound_driver()) {
		result = -ENODEV;
		goto out_device;
	}
	mode = readl(base);
	if (a6wd_reset_mode(mode, &next) || readl(base + 4) == ~0U ||
	    !((readl(base + 4) >> 11) & 31)) {
		result = -EINVAL;
		goto out_device;
	}
	/* Pin before the only control write; no unload/restore after uncertainty. */
	if (!try_module_get(THIS_MODULE)) {
		result = -ENODEV;
		goto out_device;
	}
	attempted = true;
	writel(next, base);
	actual = readl(base);
	result = ((actual & 255) == (next & 255)) ? 0 : -EIO;
	pr_notice("A6WD1 reset_mode_attempted=1 readback_ok=%u handoff_ready=0\n",
		!result);
out_device:
	device_unlock(&controller->dev);
out_file:
	fput(file);
	return result;
}

/* Kernel parameter serialization also protects snapshots and unload. */
static const struct kernel_param_ops snapshot_ops = { .get = snapshot_get };
static const struct kernel_param_ops reset_ops = { .set = reset_fd_set };
module_param_cb(snapshot, &snapshot_ops, NULL, 0444);
module_param_cb(reset_fd, &reset_ops, NULL, 0200);
MODULE_PARM_DESC(snapshot, "Read-only watchdog MODE/LENGTH and child devt");
MODULE_PARM_DESC(reset_fd, "One-shot reset-only mode using caller watchdog0 FD");

static int match_watchdog(struct device *dev, void *unused)
{
	return !strcmp(dev_name(dev), "watchdog0") && dev->devt;
}

static void release_resources(void)
{
	if (base)
		iounmap(base);
	if (watchdog)
		put_device(watchdog);
	if (controller)
		put_device(&controller->dev);
}

static int __init recovery_init(void)
{
	struct device_node *node;
	struct resource resource;
	int result = -ENODEV;
	node = of_find_compatible_node(NULL, NULL, "mediatek,mt6880-wdt");
	if (!node)
		return result;
	if (!of_device_is_available(node) ||
	    !of_device_is_compatible(node, "mediatek,mt6589-wdt") ||
	    of_address_to_resource(node, 0, &resource) ||
	    resource.start != 0x12007000 || resource_size(&resource) != 0x1000)
		goto out_node;
	controller = of_find_device_by_node(node);
	if (!controller)
		goto out_node;
	device_lock(&controller->dev);
	if (controller->dev.driver &&
	    !strcmp(controller->dev.driver->name, "mtk-wdt"))
		watchdog = device_find_child(&controller->dev, NULL, match_watchdog);
	device_unlock(&controller->dev);
	if (!watchdog)
		goto out_node;
	base = ioremap(resource.start, resource_size(&resource));
	if (!base) {
		result = -ENOMEM;
		goto out_node;
	}
	kernel_param_lock(THIS_MODULE);
	initialized = true;
	kernel_param_unlock(THIS_MODULE);
	result = 0;
out_node:
	of_node_put(node);
	if (result)
		release_resources();
	return result;
}

static void __exit recovery_exit(void)
{
	kernel_param_lock(THIS_MODULE);
	initialized = false;
	release_resources();
	kernel_param_unlock(THIS_MODULE);
}
module_init(recovery_init);
module_exit(recovery_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Stock watchdog RAM recovery qualification bridge");
