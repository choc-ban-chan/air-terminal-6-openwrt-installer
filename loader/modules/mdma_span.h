/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef AIR6_MDMA_SPAN_H
#define AIR6_MDMA_SPAN_H

#define MDMA_BUS_FIRST 0x80000000ULL
#define MDMA_BUS_END 0x100000000ULL
#define MDMA_PAGE_SHIFT 12
#define MDMA_BUS_PAGES ((MDMA_BUS_END - MDMA_BUS_FIRST) >> MDMA_PAGE_SHIFT)
#define MDMA_RX_LENGTH 1536U

/* Offsets within the profiled bus window, not a bus-to-physical mapping. */
static inline int mdma_rx_span(unsigned int low, unsigned int info,
			       unsigned long *first, unsigned long *last)
{
	unsigned long long start = ((unsigned long long)(info & 0xfU) << 32) | low;
	unsigned int length = (info >> 8) & 0xffffU;
	unsigned long long end = start + length;

	if ((info & (1U << 31)) || length != MDMA_RX_LENGTH ||
	    start < MDMA_BUS_FIRST || end > MDMA_BUS_END)
		return 0;

	*first = (start - MDMA_BUS_FIRST) >> MDMA_PAGE_SHIFT;
	*last = (end - 1 - MDMA_BUS_FIRST) >> MDMA_PAGE_SHIFT;
	return 1;
}

#endif
