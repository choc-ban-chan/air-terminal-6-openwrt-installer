/* SPDX-License-Identifier: GPL-2.0-only */
/* Clear the MT7996 state retained across a warm restart from stock Wi-Fi. */
#include "air6.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#define RESET_LOW_US 200000
#define PCIE "/sys/bus/platform/drivers/mtk-pcie/"
#define HOST0 "11280000.pcie"
#define HOST1 "11288000.pcie"
#define PRIMARY PCIE HOST0 "/pci0000:00/0000:00:00.0/0000:01:00.0/"
#define SECONDARY PCIE HOST1 "/pci0001:00/0001:00:00.0/0001:01:00.0/"
#define PCI "/sys/bus/pci/devices/"
#define PINCTRL "/sys/bus/platform/devices/10004000.pinctrl/gpio"
#define GPIO "/sys/class/gpio/"

/* MT7996 BAR0 L1 window for 0x7000xxxx. */
#define L1_REMAP 0x155024
#define L1_BASE 0x130000
#define RESET_MODE (L1_BASE + 0x532c)
#define EXTERNAL_RESET 0x90000000
#define PAD_GPIO (L1_BASE + 0x56f0)
#define PAD_COLD 0x0004a400
#define PAD_STOCK_WIFI 0x000ce400

static int matches(const char *path, const char *value)
{
	char buf[32];
	ssize_t n = read_file(path, buf, sizeof(buf));
	return n == (ssize_t)strlen(value) && !memcmp(buf, value, n);
}

static int put(const char *path, const char *value)
{
	return write_file(path, value, strlen(value), 0);
}

static int absent(const char *path)
{
	struct stat st;
	return lstat(path, &st) < 0 && errno == ENOENT;
}

static int idle(void)
{
	return matches(PRIMARY "vendor", "0x14c3\n") && matches(PRIMARY "device", "0x7990\n") &&
		matches(PRIMARY "subsystem_vendor", "0x14c3\n") &&
		matches(PRIMARY "subsystem_device", "0x6639\n") &&
		matches(SECONDARY "vendor", "0x14c3\n") && matches(SECONDARY "device", "0x7991\n") &&
		matches(PRIMARY "enable", "0\n") && matches(SECONDARY "enable", "0\n") &&
		absent(PRIMARY "driver") && absent(SECONDARY "driver");
}

/* Unbinding a host removes every device in its domain. */
static int wifi_only(void)
{
	DIR *dir = opendir(PCI);
	struct dirent *entry;
	unsigned int count = 0;
	if (!dir) return 0;
	errno = 0;
	while ((entry = readdir(dir)))
		if (!strncmp(entry->d_name, "0000:", 5) || !strncmp(entry->d_name, "0001:", 5))
			count++;
	int ok = !errno && count == 4; /* Two root ports and their endpoints. */
	closedir(dir);
	return ok;
}

/* The stock kernel numbers sysfs gpiochips by base. Reserve without driving. */
static int reserve_reset(char *line)
{
	DIR *dir = opendir(PINCTRL);
	struct dirent *entry;
	unsigned int base;
	char extra;
	if (!dir) return -1;
	while ((entry = readdir(dir))) {
		if (sscanf(entry->d_name, "gpiochip%u%c", &base, &extra) == 1) {
			closedir(dir);
			snprintf(line, 16, "%u", base + 5);
			if (!put(GPIO "export", line)) return 0;
			line[0] = 0;
			return -1;
		}
	}
	closedir(dir);
	return -1;
}

enum pad_state { UNAVAILABLE, COLD, ARMED, RESTORE_FAILED };

/* Only the first pass can arm the reset. The second verifies the new PAD. */
static enum pad_state check_pad(char *line)
{
	struct stat st;
	int fd = open(PRIMARY "resource0", O_RDWR | O_SYNC | O_CLOEXEC);
	if (fd < 0) return UNAVAILABLE;
	if (fstat(fd, &st) || st.st_size < L1_REMAP + 4) {
		close(fd);
		return UNAVAILABLE;
	}
	volatile uint32_t *bar = mmap(NULL, L1_REMAP + 4, PROT_READ | PROT_WRITE,
				      MAP_SHARED, fd, 0);
	close(fd);
	if (bar == MAP_FAILED) return UNAVAILABLE;
	enum pad_state result = UNAVAILABLE;
	uint32_t saved = bar[L1_REMAP / 4];
	if (saved == UINT32_MAX) goto out;
	uint32_t window = (saved & 0xffff) | 0x70000000;
	bar[L1_REMAP / 4] = window;
	bool mapped = bar[L1_REMAP / 4] == window;
	uint32_t pad = mapped ? bar[PAD_GPIO / 4] : UINT32_MAX;
	if (mapped) {
		if (pad == PAD_COLD) {
			result = COLD;
		} else if (line && pad == PAD_STOCK_WIFI && !bar[RESET_MODE / 4] &&
			   wifi_only() && !reserve_reset(line)) {
			bar[RESET_MODE / 4] = EXTERNAL_RESET;
			/* Flush the posted write. The mode reads back as zero. */
			(void)bar[RESET_MODE / 4];
			result = ARMED;
		}
	}
	bar[L1_REMAP / 4] = saved;
	if (bar[L1_REMAP / 4] != saved) result = RESTORE_FAILED;
	if (mapped) fprintf(stderr, "AIR6_S00 MT7996 PAD=0x%08x\n", pad);
out:
	munmap((void *)bar, L1_REMAP + 4);
	return result;
}

static int pulse_reset(const char *line)
{
	char direction[64], value[64];
	snprintf(direction, sizeof(direction), GPIO "gpio%s/direction", line);
	snprintf(value, sizeof(value), GPIO "gpio%s/value", line);
	if (put(PCIE "unbind", HOST1) || put(PCIE "unbind", HOST0) ||
	    !absent(PCIE HOST1) || !absent(PCIE HOST0) ||
	    !absent(PCI "0001:01:00.0") || !absent(PCI "0000:01:00.0")) return -1;
	/* Always attempt to release reset, even if the low check or sleep fails. */
	int failed = put(direction, "low") || !matches(value, "0\n") || usleep(RESET_LOW_US);
	if (put(value, "1") || !matches(value, "1\n") || failed) return -1;
	if (put(PCIE "bind", HOST0) || put(PCIE "bind", HOST1) || !idle() ||
	    put(PRIMARY "enable", "1")) return -1;
	enum pad_state state = check_pad(NULL);
	if (put(PRIMARY "enable", "0") || state != COLD)
		return -1;
	return 0;
}

int air6_prepare_wifi(void)
{
	char line[16] = {0};
	if (!idle() || put(PRIMARY "enable", "1")) {
		fputs("AIR6_S00 MT7996 endpoints unavailable\n", stderr);
		return 0;
	}
	enum pad_state state = check_pad(line);
	/* Unbind drops the initial enable reference together with the old device. */
	int result = state == ARMED ? pulse_reset(line) : put(PRIMARY "enable", "0");
	if ((*line && put(GPIO "unexport", line)) || result || state == RESTORE_FAILED) {
		error("MT7996 reset failed");
		return -1;
	}
	if (state == ARMED) fputs("AIR6_S00 MT7996 reset verified\n", stderr);
	if (state == UNAVAILABLE) fputs("AIR6_S00 MT7996 reset skipped\n", stderr);
	return 0;
}
