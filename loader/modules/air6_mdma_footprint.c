// SPDX-License-Identifier: GPL-2.0-only
#include <linux/bitmap.h>
#include <linux/dma-mapping.h>
#include <linux/io.h>
#include <linux/module.h>
#include <linux/of_platform.h>
#include <linux/sched.h>
#include <linux/vmalloc.h>

#include "medmcu_common.h"
#include "mdma_span.h"

#define RX_COUNT 4200U
#define RX_STRIDE 32U
#define MAX_PHYS_RUNS 64U

static const struct {
	enum MEDMCU_DESC_TYPE id;
	phys_addr_t phys;
} rings[] = {
	{ RX_DESC,   0x9fe8eec0 },
	{ RX_DESC_1, 0x9feafbc0 },
};

static int take_sample(u64 *before, unsigned long *pages)
{
	struct medmcu_desc_info_t *desc = get_desc_info();
	u8 __iomem *mapping;
	unsigned int ring, index;

	if (!desc)
		return -ENODEV;
	mapping = READ_ONCE(desc[RX_DESC].base_virt);
	if (!mapping || !IS_ALIGNED((unsigned long)mapping, sizeof(u32)))
		return -ENODEV;

	for (ring = 0; ring < ARRAY_SIZE(rings); ring++) {
		const struct medmcu_desc_info_t *d = &desc[rings[ring].id];
		u8 __iomem *base = mapping + (rings[ring].phys - rings[0].phys);

		if (READ_ONCE(d->base_virt) != base ||
		    READ_ONCE(d->phy_base) != rings[ring].phys ||
		    READ_ONCE(d->sz) != RX_COUNT * RX_STRIDE)
			return -ENODEV;

		for (index = 0; index < RX_COUNT; index++) {
			u8 __iomem *entry = base + index * RX_STRIDE;
			u32 low = readl(entry);
			u32 info = readl(entry + sizeof(u32));
			u64 pair = ((u64)info << 32) | low;
			unsigned long first, last;

			if (!mdma_rx_span(low, info, &first, &last))
				return -EINVAL;
			if (!pages)
				*before = pair;
			else if (*before != pair)
				return -EAGAIN;
			else
				bitmap_set(pages, first, last - first + 1);
			before++;
			if (!(index % 256))
				cond_resched();
		}

		if (READ_ONCE(d->base_virt) != base ||
		    READ_ONCE(d->phy_base) != rings[ring].phys ||
		    READ_ONCE(d->sz) != RX_COUNT * RX_STRIDE)
			return -EAGAIN;
	}

	return 0;
}

static int footprint_get(char *buf, const struct kernel_param *kp)
{
	const unsigned int count = ARRAY_SIZE(rings) * RX_COUNT;
	u64 *before;
	unsigned long *pages;
	unsigned long start, end, first, last = 0;
	unsigned int runs = 0;
	int ret;

	before = vmalloc(count * sizeof(*before));
	pages = vzalloc(BITS_TO_LONGS(MDMA_BUS_PAGES) * sizeof(*pages));
	if (!before || !pages) {
		ret = -ENOMEM;
		goto out;
	}

	ret = take_sample(before, NULL);
	if (ret)
		goto out;
	ret = take_sample(before, pages);
	if (ret)
		goto out;

	first = find_first_bit(pages, MDMA_BUS_PAGES);
	for (start = first; start < MDMA_BUS_PAGES;
	     start = find_next_bit(pages, MDMA_BUS_PAGES, end)) {
		end = find_next_zero_bit(pages, MDMA_BUS_PAGES, start);
		last = end;
		runs++;
	}
	if (!runs) {
		ret = -EINVAL;
		goto out;
	}

	ret = scnprintf(buf, PAGE_SIZE,
			"A6MF1 descriptors=%u bus_pages=%u bus_runs=%u "
			"bus_span_pages=%lu handoff_ready=0\n",
			count, bitmap_weight(pages, MDMA_BUS_PAGES), runs,
			last - first);
out:
	vfree(pages);
	vfree(before);
	return ret;
}

static const struct kernel_param_ops footprint_ops = {
	.get = footprint_get,
};

static int report_physical(char *buf, unsigned long *pages)
{
	unsigned long start, end, page;
	unsigned int runs = 0;
	int length;

	for (start = find_first_bit(pages, MDMA_BUS_PAGES); start < MDMA_BUS_PAGES;
	     start = find_next_bit(pages, MDMA_BUS_PAGES, end)) {
		end = find_next_zero_bit(pages, MDMA_BUS_PAGES, start);
		if (++runs > MAX_PHYS_RUNS)
			return -E2BIG;
		for (page = start; page < end; page++) {
			if (!pfn_valid((MDMA_BUS_FIRST >> MDMA_PAGE_SHIFT) + page))
				return -ERANGE;
		}
	}
	if (!runs)
		return -EINVAL;

	length = scnprintf(buf, PAGE_SIZE,
			   "A6MF2 descriptors=%zu phys_pages=%u runs=%u handoff_ready=0\n",
			   ARRAY_SIZE(rings) * RX_COUNT,
			   bitmap_weight(pages, MDMA_BUS_PAGES), runs);
	for (start = find_first_bit(pages, MDMA_BUS_PAGES); start < MDMA_BUS_PAGES;
	     start = find_next_bit(pages, MDMA_BUS_PAGES, end)) {
		end = find_next_zero_bit(pages, MDMA_BUS_PAGES, start);
		length += scnprintf(buf + length, PAGE_SIZE - length,
				    "A6MR2 %llx %llx\n",
				    MDMA_BUS_FIRST + ((u64)start << MDMA_PAGE_SHIFT),
				    MDMA_BUS_FIRST + ((u64)end << MDMA_PAGE_SHIFT));
	}
	return length;
}

static int physical_get(char *buf, const struct kernel_param *kp)
{
	struct device_node *node;
	struct platform_device *pdev;
	struct device *dev;
	u64 *before;
	unsigned long *pages;
	int ret = -ENOMEM;

	BUILD_BUG_ON(PAGE_SHIFT != MDMA_PAGE_SHIFT);
	node = of_find_node_by_path("/medmcu@15f00000");
	if (!node)
		return -ENODEV;
	pdev = of_find_device_by_node(node);
	of_node_put(node);
	if (!pdev)
		return -ENODEV;

	dev = &pdev->dev;
	before = vmalloc(ARRAY_SIZE(rings) * RX_COUNT * sizeof(*before));
	pages = vzalloc(BITS_TO_LONGS(MDMA_BUS_PAGES) * sizeof(*pages));
	if (!before || !pages)
		goto out;

	/* The stock probe maps RX buffers against this platform device. */
	device_lock(dev);
	if (!dev->driver || strcmp(dev->driver->name, "medmcu")) {
		ret = -ENODEV;
	} else if (!dma_is_direct(get_dma_ops(dev)) || dev->dma_pfn_offset) {
		ret = -EOPNOTSUPP;
	} else {
		ret = take_sample(before, NULL);
		if (!ret)
			ret = take_sample(before, pages);
		if (!ret)
			ret = report_physical(buf, pages);
	}
	device_unlock(dev);
out:
	vfree(pages);
	vfree(before);
	put_device(dev);
	return ret;
}

static const struct kernel_param_ops physical_ops = {
	.get = physical_get,
};

module_param_cb(footprint, &footprint_ops, NULL, 0400);
module_param_cb(physical, &physical_ops, NULL, 0400);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Air Terminal 6 MDMA RX bus-page footprint observer");
