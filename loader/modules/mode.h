/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef AIR6_WATCHDOG_MODE_H
#define AIR6_WATCHDOG_MODE_H
static inline int a6wd_reset_mode(unsigned int mode, unsigned int *next)
{
	if (mode == ~0U || (mode & 5U) != 5U)
		return -1;
	/* Only IRQ_EN (3) and DUAL_EN (6) change; preserve reset routing. */
	*next = (mode & ~0x48U) | 0x22000000U;
	return 0;
}
#endif
