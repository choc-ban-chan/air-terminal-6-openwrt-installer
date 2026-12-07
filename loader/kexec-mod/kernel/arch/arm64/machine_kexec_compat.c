/*
 * Arch-specific compatibility layer for enabling kexec as loadable kernel
 * module.
 *
 * Copyright (C) 2021 Fabian Mastenbroek.
 *
 * This program is free software; you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation; either version 2 of the License, or
 * (at your option) any later version.
 */

#define pr_fmt(fmt) "kexec_mod_arm64: " fmt

#include <linux/version.h>
#include <linux/mm_types.h>
#include <linux/kexec.h>
#include <linux/bitops.h>
#include <linux/kallsyms.h>
#include <linux/uaccess.h>
#include <linux/slab.h>
#include <asm/uaccess.h>
#include <asm/virt.h>

/* These kernel symbols need to be dynamically resolved at runtime
 * using kallsym due to them not being exposed to kernel modules */
static void (*cpu_do_switch_mm_ptr)(unsigned long, struct mm_struct *);
static void (*__flush_dcache_area_ptr)(void *, size_t);
static void (*__hyp_set_vectors_ptr)(phys_addr_t);

void cpu_do_switch_mm(unsigned long pgd_phys, struct mm_struct *mm)
{
	cpu_do_switch_mm_ptr(pgd_phys, mm);
}

void __flush_dcache_area(void *addr, size_t len)
{
	__flush_dcache_area_ptr(addr, len);
}

void __hyp_set_vectors(phys_addr_t phys_vector_base)
{
	__hyp_set_vectors_ptr(phys_vector_base);
}

void __hyp_set_vectors_nop(phys_addr_t phys_vector_base)
{}


/* These kernel symbols are stubbed since they are not available
 * in the host kernel */
bool cpus_are_stuck_in_kernel(void)
{
	return false;
}

/* These symbols need to be resolved using by extracting their
 * addresses from symbols that are exposed to kernel modules */
u64 idmap_t0sz = TCR_T0SZ(VA_BITS);
u32 __boot_cpu_mode[2];

/* The stock boot-mode routine starts with ADRP x1 and ADD x1, x1. */
static int __init_cpu_boot_mode(void)
{
	unsigned long entry = kallsyms_lookup_name("set_cpu_boot_mode_flag");
	unsigned long address;
	u32 insn[2], mode[2];
	u32 immediate;

	if (!entry)
		return -ENOENT;
	if (probe_kernel_read(insn, (void *)entry, sizeof(insn)))
		return -EFAULT;
	if ((insn[0] & 0x9f00001f) != 0x90000001 ||
	    (insn[1] & 0xffc003ff) != 0x91000021)
		return -EINVAL;

	immediate = (((insn[0] >> 5) & 0x7ffff) << 2) |
		    ((insn[0] >> 29) & 3);
	address = (entry & ~0xfffUL) + sign_extend64(immediate, 20) * 4096;
	address += (insn[1] >> 10) & 0xfff;
	if (address & (sizeof(u32) - 1))
		return -EINVAL;
	if (probe_kernel_read(mode, (void *)address, sizeof(mode)))
		return -EFAULT;
	if (mode[0] != mode[1] ||
	    (mode[0] != BOOT_CPU_MODE_EL1 && mode[0] != BOOT_CPU_MODE_EL2))
		return -EINVAL;

	memcpy(__boot_cpu_mode, mode, sizeof(mode));
	pr_info("Detected boot CPU mode: 0x%x.\n", mode[0]);
	return 0;
}

static void *__hyp_shim;

/**
 * This function allocates a page which will contain the hypervisor shim.
 *
 * Previously, we set vbar_el2 to point directly to __hyp_shim_vectors.
 * However, we found that sometimes, the shim vectors would span two
 * non-consecutive physical pages, which would cause it to jump into unknown
 * memory.
 *
 * Our solution is to allocate a single page on which we place the hypervisor
 * shim in order to ensure that relative jumps without the MMU still work
 * properly.
 */
static int __init_hyp_shim(void)
{
	extern const u32 __hyp_shim_size;
	extern void __hyp_shim_vectors(void);

	__hyp_shim = alloc_pages_exact(__hyp_shim_size, GFP_KERNEL);

	if (!__hyp_shim) {
		return -ENOMEM;
	}

	memcpy(__hyp_shim, __hyp_shim_vectors, __hyp_shim_size);

	pr_info("Hypervisor shim created at 0x%llx [%u bytes].\n", virt_to_phys(__hyp_shim), __hyp_shim_size);
	return 0;
}


/*
 * cpu_do_switch_mm() only reads the ASID from this object when the identity
 * map is installed.  It is deliberately left zeroed so the reserved ASID 0
 * keeps the CnP attribute off.  Do not derive its pgd from TTBR1_EL1: that
 * register carries attribute bits, the previous 32-bit read truncated it and
 * the result was used to walk page tables that were not ours.
 */
struct mm_struct init_mm;


static void *ksym(const char *name)
{
	return (void *) kallsyms_lookup_name(name);
}

int machine_kexec_compat_load(int detect_el2, int shim_hyp)
{
	if (!(cpu_do_switch_mm_ptr = ksym("cpu_do_switch_mm"))
	    || !(__flush_dcache_area_ptr = ksym("__flush_dcache_area")))
		return -ENOENT;

	/* Find boot CPU mode */
	__boot_cpu_mode[0] = BOOT_CPU_MODE_EL1;
	__boot_cpu_mode[1] = BOOT_CPU_MODE_EL1;

	if (!detect_el2) {
		pr_info("EL2 kexec not supported.\n");
	} else {
		int ret = __init_cpu_boot_mode();

		if (ret) {
			pr_err("Failed to detect boot CPU mode: %d.\n", ret);
			return ret;
		}
	}

	/* Enable shimming the hypervisor vectors */
	__hyp_set_vectors_ptr = __hyp_set_vectors_nop;
	if (shim_hyp) {
		pr_info("Enabling shim for hypervisor vectors.\n");

		if (__init_hyp_shim() < 0) {
			pr_err("Failed to initialize hypervisor shim.\n");
		} else if (detect_el2 && !(__hyp_set_vectors_ptr = ksym("__hyp_set_vectors"))) {
			pr_err("Not able to shim hypervisor vectors.\n");
			__hyp_set_vectors_ptr = __hyp_set_vectors_nop;
		} else if (!detect_el2) {
			pr_warn("Hypervisor shim unnecessary without EL2 detection.\n");
		}
	} else {
		__hyp_shim = NULL;
	}
	return 0;
}

void machine_kexec_compat_unload(void)
{
	extern const u32 __hyp_shim_size;

	if (__hyp_shim) {
		free_pages_exact(__hyp_shim, __hyp_shim_size);
		__hyp_shim = NULL;
	}
}

void machine_kexec_compat_prereset(void)
{
	__hyp_set_vectors(virt_to_phys(__hyp_shim));
}
