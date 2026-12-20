/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef AIR6_STOCK_SLOT_H
#define AIR6_STOCK_SLOT_H

#include <stdint.h>
#include <stdio.h>
#include <string.h>

struct stock_slot {
	char id;
	const char *name, *label;
	unsigned int start;
};

static const struct stock_slot slot_a = { 'a', "mmcblk0p26", "rootfs_a", 643136 };
static const struct stock_slot slot_b = { 'b', "mmcblk0p39", "rootfs_b", 1187904 };

static inline const struct stock_slot *stock_context(char *cmdline)
{
	const struct stock_slot *slot = NULL;
	char *save, *token, *root = NULL;
	int inits = 0;

	/* Whitespace splitting cannot disambiguate quoted arguments. */
	if (strchr(cmdline, '"'))
		return NULL;
	for (token = strtok_r(cmdline, " \t\n", &save); token; token = strtok_r(NULL, " \t\n", &save)) {
		if (!strncmp(token, "root=", 5)) {
			if (root || strncmp(token, "root=/dev/", 10))
				return NULL;
			root = token + 10;
		}
		if (!strncmp(token, "bootslot=", 9)) {
			if (slot)
				return NULL;
			if (!strcmp(token, "bootslot=a"))
				slot = &slot_a;
			else if (!strcmp(token, "bootslot=b"))
				slot = &slot_b;
			else
				return NULL;
		}
		if (!strncmp(token, "init=", 5)) {
			if (strcmp(token, "init=/etc/preinit"))
				return NULL;
			inits++;
		}
		if (!strcmp(token, "bootslot") || !strcmp(token, "--") || !strcmp(token, "air6_bypass=1") ||
		    !strncmp(token, "rdinit=", 7) || !strncmp(token, "initcall_blacklist=", 19) ||
		    !strncmp(token, "initcall-blacklist=", 19))
			return NULL;
	}
	return slot && root && !strcmp(root, slot->name) && inits == 1 ? slot : NULL;
}

static inline int stock_extent(const struct stock_slot *slot, const char *label,
			       uint64_t start, uint64_t sectors)
{
	return !strcmp(label, slot->label) && start == slot->start && sectors == 262144;
}

enum { BCAB_SIZE = 20, MAX_RETRY = 2 };

/* Require the running slot to be preferred and the recovery slot to be clean. */
static inline int stock_control(const struct stock_slot *slot, const unsigned char *control)
{
	int active = slot->id == 'a' ? 12 : 17;
	unsigned char expected[BCAB_SIZE] = {
		0, 0, 0, 0, 'B', 'C', 'A', 'B', 1, 2, 0, 0,
		14, 0, 1, 0, 0, 14, 0, 1
	};
	expected[active] = 15;
	expected[active + 1] = control[active + 1];
	return control[active + 1] <= MAX_RETRY && !memcmp(control, expected, sizeof(expected));
}

static inline int stock_append(char *out, size_t size, const char *uuid,
			       const struct stock_slot *slot, const char *version)
{
	return snprintf(out, size,
		"--append=console=ttyS0,115200 root=PARTUUID=%s rootfstype=squashfs rootwait ro "
		"bootslot=%c watchdog.open_timeout=90 watchdog.stop_on_reboot=0 earlycon panic=3 "
		"air6_loader.version=%s", uuid, slot->id, version);
}

#endif
