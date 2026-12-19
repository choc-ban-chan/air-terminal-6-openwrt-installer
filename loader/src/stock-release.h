/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef AIR6_STOCK_RELEASE_H
#define AIR6_STOCK_RELEASE_H

#include <stdbool.h>
#include <string.h>

/* UTS_RELEASE has at most 64 bytes. Allow local versions and a Git '+'. */
static inline bool stock_release(const char *release)
{
	const char *suffix;
	const char *chars = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789";

	if (strncmp(release, "5.4.", 4) || strlen(release) > 64)
		return false;
	suffix = release + 4;
	if (*suffix < '0' || *suffix > '9')
		return false;
	suffix += strspn(suffix, "0123456789");
	if (!*suffix || !strcmp(suffix, "+"))
		return true;
	if (!strchr("-._+", *suffix) || !suffix[1] || !strchr(chars, suffix[1]))
		return false;
	for (suffix++; *suffix; suffix++)
		if (!strchr(chars, *suffix) && !strchr("-._+", *suffix))
			return false;
	return true;
}

#endif
