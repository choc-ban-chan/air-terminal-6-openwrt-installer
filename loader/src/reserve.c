/* SPDX-License-Identifier: GPL-2.0-only */
#include "air6.h"
#include <inttypes.h>
#include <libfdt.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Match the physical report from the stock MDMA module. End addresses are exclusive. */
#define MAX_RUNS 64
#define PAGE_BYTES 4096

int reserve_fdt(void *board, size_t capacity, const char *census)
{
	fdt64_t ranges[2 * MAX_RUNS];
	uint64_t previous = 0;
	size_t count = 0;
	uint64_t pages = 0;
	unsigned int expected_pages = 0, expected_runs = 0;
	const char *line = census;
	int used = 0;

	if (sscanf(line, "A6MF2 descriptors=8400 phys_pages=%u runs=%u handoff_ready=0%n",
	           &expected_pages, &expected_runs, &used) != 2 || !used ||
	           line[used] != '\n' || !expected_pages || !expected_runs)
		return -1;
	line += used + 1;
	while (*line) {
		uint64_t start, end;
		if (count == MAX_RUNS || strncmp(line, "A6MR2 ", 6))
			return -1;
		line += 6;
		size_t digits = strspn(line, "0123456789abcdef");
		if (!digits || digits > 16 || line[digits] != ' ')
			return -1;
		start = strtoull(line, NULL, 16);
		line += digits + 1;
		digits = strspn(line, "0123456789abcdef");
		if (!digits || digits > 16 || (line[digits] && line[digits] != '\n'))
			return -1;
		end = strtoull(line, NULL, 16);
		line += digits;
		if (end <= start || start < previous ||
		    ((start | end) & (PAGE_BYTES - 1)))
			return -1;
		ranges[count * 2] = cpu_to_fdt64(start);
		ranges[count * 2 + 1] = cpu_to_fdt64(end - start);
		previous = end;
		count++;
		pages += (end - start) / PAGE_BYTES;
		if (*line == '\n')
			line++;
	}
	if (pages != expected_pages || count != expected_runs)
		return -1;
	int chosen = fdt_path_offset(board, "/chosen"), len;
	if (!count || chosen < 0 || fdt_getprop(board, chosen, "openwrt,air6-mdma-reservations", &len) ||
	    len != -FDT_ERR_NOTFOUND || fdt_open_into(board, board, (int)capacity) ||
	    fdt_setprop(board, chosen, "openwrt,air6-mdma-reservations", ranges, (int)(count * 2 * sizeof(*ranges))))
		return -1;
	for (size_t i = 0; i < count; i++)
		if (fdt_add_mem_rsv(board, fdt64_to_cpu(ranges[2 * i]), fdt64_to_cpu(ranges[2 * i + 1])))
			return -1;
	return fdt_pack(board);
}
