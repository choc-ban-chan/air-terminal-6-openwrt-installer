/*
 * Identity paging setup for kexec_mod.
 *
 * Copyright (C) 2021 Fabian Mastenbroek.
 *
 * This program is free software; you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation; either version 2 of the License, or
 * (at your option) any later version.
 */

#define MODULE_NAME "kexec_mod_arm64"
#define pr_fmt(fmt) MODULE_NAME ": " fmt

#include <linux/mm.h>
#include <linux/vmalloc.h>
#include <asm/memory.h>
#include <asm/pgtable.h>
#include <asm/mmu_context.h>

#include "idmap.h"

#ifdef CONFIG_ARM64_64K_PAGES
#define IDMAP_BLOCK_SHIFT	PAGE_SHIFT
#define IDMAP_BLOCK_SIZE	PAGE_SIZE
#define IDMAP_TABLE_SHIFT	PMD_SHIFT
#else
#define IDMAP_BLOCK_SHIFT	SECTION_SHIFT
#define IDMAP_BLOCK_SIZE	SECTION_SIZE
#define IDMAP_TABLE_SHIFT	PUD_SHIFT
#endif

#define block_index(addr) (((addr) >> IDMAP_BLOCK_SHIFT) & (PTRS_PER_PTE - 1))
#define block_align(addr) (((addr) >> IDMAP_BLOCK_SHIFT) << IDMAP_BLOCK_SHIFT)

#define IDMAP_TABLES		2

/*
 * Initial memory map attributes.
 */
#ifndef CONFIG_SMP
#define PTE_FLAGS	PTE_TYPE_PAGE | PTE_AF
#define PMD_FLAGS	PMD_TYPE_SECT | PMD_SECT_AF
#else
#define PTE_FLAGS	PTE_TYPE_PAGE | PTE_AF | PTE_SHARED
#define PMD_FLAGS	PMD_TYPE_SECT | PMD_SECT_AF | PMD_SECT_S
#endif

#ifdef CONFIG_ARM64_64K_PAGES
#define MM_MMUFLAGS	PTE_ATTRINDX(MT_NORMAL) | PTE_FLAGS
#else
#define MM_MMUFLAGS	PMD_ATTRINDX(MT_NORMAL) | PMD_FLAGS
#endif

pgd_t kexec_idmap_pg_dir[PTRS_PER_PGD] __attribute__ ((aligned (PAGE_SIZE)));
pte_t kexec_idmap_pt[IDMAP_TABLES * PTRS_PER_PTE] __attribute__ ((aligned (PAGE_SIZE)));
pgd_t kexec_idmap_empty_root[PTRS_PER_PGD] __attribute__ ((aligned (PAGE_SIZE)));

static phys_addr_t kexec_idmap_pg_dir_pa;
static phys_addr_t kexec_idmap_empty_root_pa;

extern void __cpu_soft_restart(unsigned el2_switch,
	unsigned long entry, unsigned long arg0, unsigned long arg1,
	unsigned long arg2);

/*
 * Resolve the physical address of a symbol placed in the module area.
 *
 * Module memory is mapped with vmalloc page tables, so vmalloc_to_page()
 * performs the translation with the running kernel's own page tables.  This
 * avoids rebuilding a page-table walker around a private mm.  Addresses
 * outside the module area, failed walks and huge mappings return zero so the
 * callers can fail closed.
 */
phys_addr_t kexec_pa_symbol(void *ptr)
{
	unsigned long va = (unsigned long) ptr;
	struct page *page;

	if (va < MODULES_VADDR || va >= MODULES_END)
		return 0;

	page = vmalloc_to_page(ptr);
	if (!page)
		return 0;

	return page_to_phys(page) + (va & ~PAGE_MASK);
}

struct kexec_idmap_pmd_slot {
	unsigned long pdx;
	pte_t *pmd;
};

static int kexec_idmap_map(struct kexec_idmap_pmd_slot *slots,
			   pte_t **next_pmd, phys_addr_t pa)
{
	pte_t *pmd = NULL;
	phys_addr_t table_pa;
	unsigned long pdx;
	int i;

	if (!pa)
		return -EINVAL;
	if (pa >= (1UL << VA_BITS))
		return -ERANGE;

	pdx = pgd_index(pa);
	for (i = 0; i < IDMAP_TABLES; i++) {
		if (slots[i].pmd && slots[i].pdx == pdx) {
			pmd = slots[i].pmd;
			break;
		}
	}

	if (!pmd) {
		if (*next_pmd + PTRS_PER_PTE >
		    kexec_idmap_pt + IDMAP_TABLES * PTRS_PER_PTE)
			return -ENOSPC;

		pmd = *next_pmd;
		*next_pmd += PTRS_PER_PTE;

		table_pa = kexec_pa_symbol(pmd);
		if (!table_pa)
			return -EINVAL;

		for (i = 0; i < IDMAP_TABLES; i++) {
			if (!slots[i].pmd) {
				slots[i].pdx = pdx;
				slots[i].pmd = pmd;
				break;
			}
		}

		kexec_idmap_pg_dir[pdx] = __pgd(table_pa | PMD_TYPE_TABLE);
	}

	pmd[block_index(pa)] = __pte(block_align(pa) | MM_MMUFLAGS);
	return 0;
}

int kexec_idmap_setup(void)
{
	int i, ret;
	struct kexec_idmap_pmd_slot slots[IDMAP_TABLES] = {};
	pte_t *next_pmd = kexec_idmap_pt;
	void *ptrs[4] = {kexec_idmap_pg_dir,
			 kexec_idmap_pt,
			 kexec_idmap_pt + PTRS_PER_PTE,
			 __cpu_soft_restart};

	/* Clear the idmap page tables and the empty translation root. */
	memset(kexec_idmap_pg_dir, 0, sizeof(kexec_idmap_pg_dir));
	memset(kexec_idmap_pt, 0, sizeof(kexec_idmap_pt));
	memset(kexec_idmap_empty_root, 0, sizeof(kexec_idmap_empty_root));

	/*
	 * Record the raw register for diagnosis.  Its attribute bits must not
	 * be used to derive a page-table pointer.
	 */
	pr_info("TTBR1_EL1: 0x%llx\n", read_sysreg(ttbr1_el1));

	kexec_idmap_pg_dir_pa = kexec_pa_symbol(kexec_idmap_pg_dir);
	kexec_idmap_empty_root_pa = kexec_pa_symbol(kexec_idmap_empty_root);
	if (!kexec_idmap_pg_dir_pa || !kexec_idmap_empty_root_pa) {
		pr_err("Cannot translate the identity-map page tables\n");
		return -EINVAL;
	}

	for (i = 0; i < sizeof(ptrs) / sizeof(ptrs[0]); i++) {
		ret = kexec_idmap_map(slots, &next_pmd, kexec_pa_symbol(ptrs[i]));
		if (ret) {
			pr_err("Cannot identity-map entry %d: %d\n", i, ret);
			return ret;
		}
	}

	return 0;
}

void kexec_idmap_install(void)
{
	/* Install an empty translation root before flushing the old mappings. */
	write_sysreg(phys_to_ttbr(kexec_idmap_empty_root_pa), ttbr0_el1);
	isb();
	flush_tlb_all();
	cpu_set_idmap_tcr_t0sz();

	cpu_do_switch_mm(kexec_idmap_pg_dir_pa, &init_mm);
}
