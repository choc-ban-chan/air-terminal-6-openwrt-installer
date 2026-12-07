/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef AIR6_FIT_H
#define AIR6_FIT_H
#include <stddef.h>
#include <stdint.h>
#define AIR6_FIT_MAX (256U * 1024U * 1024U)
#define AIR6_KERNEL_MAX (256U * 1024U * 1024U)
#define AIR6_DTB_MAX (1024U * 1024U)
struct air6_fit {
 void *blob, *dtb_buffer, *kernel_buffer;
 size_t size, kernel_size, dtb_size;
 const void *kernel, *dtb;
};
/* capacity is the verified file/partition extent, never a claimed FIT size. */
int air6_fit_read(int fd, uint64_t capacity, struct air6_fit *fit);
void air6_fit_free(struct air6_fit *fit);
int air6_fit_extract(const struct air6_fit *fit, const char *directory);
#endif
