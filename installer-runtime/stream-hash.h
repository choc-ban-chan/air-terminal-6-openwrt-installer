/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef STREAM_HASH_H
#define STREAM_HASH_H
#include <stddef.h>
#include <stdint.h>
struct hash { uint32_t h[8]; uint64_t bytes; unsigned char block[64]; };
struct hash hash_initial(void);
void hash_update(struct hash *, const void *, size_t);
void hash_finish(struct hash *, unsigned char [32]);
#endif
