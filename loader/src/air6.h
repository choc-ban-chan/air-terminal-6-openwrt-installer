/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef AIR6_H
#define AIR6_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>

#include "fit.h"
#define FDT_LIMIT (1024 * 1024)
#define TOOLS "/usr/libexec/air6-boot"

struct air6_partition {
	char name[64], label[80];
	uint64_t start, sectors;
	dev_t dev;
};
struct air6_storage { struct air6_partition kernel, root, stock, misc; };
struct stock_slot;
int air6_layout(struct air6_storage *storage, const struct stock_slot *slot);
int air6_identity(int fd, const struct air6_partition *partition);
int air6_open(const struct air6_partition *partition);
int air6_root_valid(int fd, uint64_t sectors);
int air6_root_uuid(const struct air6_partition *root, char uuid[37]);
int air6_unused(const struct air6_partition *partition);

void error(const char *message);
ssize_t read_file(const char *path, void *buffer, size_t capacity);
int write_file(const char *path, const void *buffer, size_t size, int exclusive);
int command(const char *const args[]);
int output(const char *const args[], char *buffer, size_t capacity);
int reserve_fdt(void *board, size_t capacity, const char *census);
int air6_prepare_wifi(void);
#endif
