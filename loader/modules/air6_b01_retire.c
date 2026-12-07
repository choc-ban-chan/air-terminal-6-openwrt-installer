// SPDX-License-Identifier: GPL-2.0-only
/*
 * Fail-closed MT6990 MEDSYS + NETSYS (+ SSUSB_TOP) retirement module
 * executed immediately before kexec -e in unsuppressed early Slot B.
 */
#include <linux/arm-smccc.h>
#include <linux/delay.h>
#include <linux/io.h>
#include <linux/iopoll.h>
#include <linux/module.h>

#define SPM_MEDSYS_CTL		0xe4c
#define SPM_NETSYS_CTL		0xe50
#define SPM_SSUSB_CTL		0xe54
#define SPM_NETSYS_SRAM_CON	0xf20
#define SPM_PWR_STATUS		0xf38
#define SPM_PWR_STATUS_2ND	0xf3c

#define SSUSB_STA_MASK		BIT(18)
#define MEDSYS_STA_MASK		BIT(20)
#define NETSYS_STA_MASK		BIT(21)

#define PWR_RST_B_BIT		BIT(0)
#define PWR_ISO_BIT		BIT(1)
#define PWR_ON_BIT		BIT(2)
#define PWR_ON_2ND_BIT		BIT(3)
#define PWR_CLK_DIS_BIT		BIT(4)
#define PWR_SRAM_CLKISO_BIT	BIT(5)
#define PWR_SRAM_ISOINT_B_BIT	BIT(6)

#define POLL_DELAY_US		10
#define POLL_TIMEOUT_US		50000

struct bp_step {
	u32 set_ofs;
	u32 sta_ofs;
	u32 mask;
};

static const struct bp_step medsys_bp[5] = {
	{ 0xba4, 0xbb0, 0x00006000 },
	{ 0x2a8, 0x258, 0x00300000 },
	{ 0xb84, 0xb90, 0x00001000 },
	{ 0x2a8, 0x258, 0x000c0000 },
	{ 0x2a0, 0x228, 0x00001000 },
};

static const struct bp_step netsys_bp[7] = {
	{ 0xb84, 0xb90, 0x00000020 },
	{ 0xba4, 0xbb0, 0x00000020 },
	{ 0x714, 0x724, 0x00007e00 },
	{ 0xb84, 0xb90, 0x00000004 },
	{ 0xba4, 0xbb0, 0x00000004 },
	{ 0x2a0, 0x228, 0x00000100 },
	{ 0x714, 0x724, 0x10000000 },
};

static const struct bp_step ssusb_bp = { 0x2a8, 0x258, BIT(9) };

static void __iomem *spm, *infra, *fe;
static bool initialized, retired;
static char report_buf[2048];
static size_t report_len;

static void rep_printf(const char *fmt, ...)
{
	va_list ap;

	if (report_len >= sizeof(report_buf) - 1)
		return;
	va_start(ap, fmt);
	report_len += vscnprintf(report_buf + report_len,
				 sizeof(report_buf) - report_len, fmt, ap);
	va_end(ap);
}

static int assert_bp(const struct bp_step *s, u32 *out)
{
	u32 val;
	int ret;

	writel(s->mask, infra + s->set_ofs);
	ret = readl_poll_timeout_atomic(infra + s->sta_ofs, val,
					(val & s->mask) == s->mask,
					POLL_DELAY_US, POLL_TIMEOUT_US);
	*out = val;
	return ret;
}

static int retire_medsys(void)
{
	struct arm_smccc_res res;
	u32 val, tmp;
	int i, ret;

	arm_smccc_smc(0xc2000528, 7, 0, 0, 0, 0, 0, 0, &res);
	rep_printf("smc_wdt_disable=%ld\n", (long)res.a0);
	if (res.a0)
		return -EREMOTEIO;
	arm_smccc_smc(0xc2000528, 1, 0, 0, 0, 0, 0, 0, &res);
	rep_printf("smc_rstn_set=%ld\n", (long)res.a0);
	if (res.a0)
		return -EREMOTEIO;

	for (i = 0; i < 5; i++) {
		ret = assert_bp(&medsys_bp[i], &val);
		if (ret) {
			rep_printf("medsys_bp[%d] FAIL sta=%08x\n", i, val);
			return ret;
		}
	}

	val = readl(spm + SPM_MEDSYS_CTL) | BIT(8);
	writel(val, spm + SPM_MEDSYS_CTL);
	udelay(2);
	val = readl(spm + SPM_MEDSYS_CTL) | BIT(9);
	writel(val, spm + SPM_MEDSYS_CTL);
	ret = readl_poll_timeout_atomic(spm + SPM_MEDSYS_CTL, tmp,
					(tmp & 0x3000) == 0x3000,
					POLL_DELAY_US, POLL_TIMEOUT_US);
	if (ret) {
		rep_printf("medsys_sram_pdn FAIL e4c=%08x\n", tmp);
		return ret;
	}

	val = readl(spm + SPM_MEDSYS_CTL) | PWR_SRAM_CLKISO_BIT;
	writel(val, spm + SPM_MEDSYS_CTL);
	udelay(1);
	val &= ~PWR_SRAM_ISOINT_B_BIT;
	writel(val, spm + SPM_MEDSYS_CTL);

	val = readl(spm + SPM_MEDSYS_CTL) & ~BIT(10);
	writel(val, spm + SPM_MEDSYS_CTL);
	udelay(2);
	val = readl(spm + SPM_MEDSYS_CTL) & ~BIT(11);
	writel(val, spm + SPM_MEDSYS_CTL);
	ret = readl_poll_timeout_atomic(spm + SPM_MEDSYS_CTL, tmp,
					(tmp & 0xc000) == 0,
					POLL_DELAY_US, POLL_TIMEOUT_US);
	if (ret) {
		rep_printf("medsys_sram_slp FAIL e4c=%08x\n", tmp);
		return ret;
	}

	val = readl(spm + SPM_MEDSYS_CTL);
	val |= PWR_ISO_BIT;
	writel(val, spm + SPM_MEDSYS_CTL);
	val |= PWR_CLK_DIS_BIT;
	writel(val, spm + SPM_MEDSYS_CTL);
	val &= ~PWR_RST_B_BIT;
	writel(val, spm + SPM_MEDSYS_CTL);
	val &= ~PWR_ON_BIT;
	writel(val, spm + SPM_MEDSYS_CTL);
	val &= ~PWR_ON_2ND_BIT;
	writel(val, spm + SPM_MEDSYS_CTL);

	ret = readl_poll_timeout_atomic(spm + SPM_PWR_STATUS, tmp,
					!(tmp & MEDSYS_STA_MASK) &&
					!(readl(spm + SPM_PWR_STATUS_2ND) & MEDSYS_STA_MASK),
					POLL_DELAY_US, POLL_TIMEOUT_US);
	rep_printf("medsys_off e4c=%08x f38=%08x f3c=%08x ret=%d\n",
		   readl(spm + SPM_MEDSYS_CTL),
		   readl(spm + SPM_PWR_STATUS),
		   readl(spm + SPM_PWR_STATUS_2ND), ret);
	return ret;
}

static int retire_netsys(void)
{
	u32 val, tmp, mdma_glo;
	int i, ret;

	/* Verify MDMA not busy before retiring NETSYS */
	mdma_glo = readl(fe + 0x5604);
	rep_printf("pre_netsys_off mdma_glo=%08x fdma_glo=%08x\n",
		   mdma_glo, readl(fe + 0x5a04));
	if (mdma_glo & 0xa) {
		rep_printf("mdma_busy FAIL mdma_glo=%08x\n", mdma_glo);
		return -EBUSY;
	}

	for (i = 0; i < 7; i++) {
		ret = assert_bp(&netsys_bp[i], &val);
		if (ret) {
			rep_printf("netsys_bp[%d] FAIL sta=%08x\n", i, val);
			return ret;
		}
	}

	val = readl(spm + SPM_NETSYS_SRAM_CON) | (0x3f << 7);
	writel(val, spm + SPM_NETSYS_SRAM_CON);
	ret = readl_poll_timeout_atomic(spm + SPM_NETSYS_SRAM_CON, tmp,
					(tmp & (0x3f << 19)) == (0x3f << 19),
					POLL_DELAY_US, POLL_TIMEOUT_US);
	if (ret) {
		rep_printf("netsys_sram_pdn FAIL f20=%08x\n", tmp);
		return ret;
	}

	val = readl(spm + SPM_NETSYS_CTL);
	val |= PWR_ISO_BIT;
	writel(val, spm + SPM_NETSYS_CTL);
	val |= PWR_CLK_DIS_BIT;
	writel(val, spm + SPM_NETSYS_CTL);
	val &= ~PWR_RST_B_BIT;
	writel(val, spm + SPM_NETSYS_CTL);
	val |= BIT(8);
	writel(val, spm + SPM_NETSYS_CTL);
	val &= ~PWR_ON_BIT;
	writel(val, spm + SPM_NETSYS_CTL);
	val &= ~PWR_ON_2ND_BIT;
	writel(val, spm + SPM_NETSYS_CTL);

	ret = readl_poll_timeout_atomic(spm + SPM_PWR_STATUS, tmp,
					!(tmp & NETSYS_STA_MASK) &&
					!(readl(spm + SPM_PWR_STATUS_2ND) & NETSYS_STA_MASK),
					POLL_DELAY_US, POLL_TIMEOUT_US);
	rep_printf("netsys_off e50=%08x f20=%08x f38=%08x f3c=%08x ret=%d\n",
		   readl(spm + SPM_NETSYS_CTL),
		   readl(spm + SPM_NETSYS_SRAM_CON),
		   readl(spm + SPM_PWR_STATUS),
		   readl(spm + SPM_PWR_STATUS_2ND), ret);
	return ret;
}

static int retire_ssusb(void)
{
	u32 val, tmp;
	int ret;

	if (!(readl(spm + SPM_PWR_STATUS) & SSUSB_STA_MASK)) {
		rep_printf("ssusb_off already_off\n");
		return 0;
	}

	ret = assert_bp(&ssusb_bp, &val);
	if (ret) {
		rep_printf("ssusb_bp FAIL sta=%08x\n", val);
		return ret;
	}

	val = readl(spm + SPM_SSUSB_CTL) | BIT(8);
	writel(val, spm + SPM_SSUSB_CTL);
	ret = readl_poll_timeout_atomic(spm + SPM_SSUSB_CTL, tmp,
					(tmp & BIT(12)) == BIT(12),
					POLL_DELAY_US, POLL_TIMEOUT_US);
	if (ret) {
		rep_printf("ssusb_sram_pdn FAIL e54=%08x\n", tmp);
		return ret;
	}

	val = readl(spm + SPM_SSUSB_CTL);
	val |= PWR_ISO_BIT;
	writel(val, spm + SPM_SSUSB_CTL);
	val |= PWR_CLK_DIS_BIT;
	writel(val, spm + SPM_SSUSB_CTL);
	val &= ~PWR_RST_B_BIT;
	writel(val, spm + SPM_SSUSB_CTL);
	val &= ~PWR_ON_BIT;
	writel(val, spm + SPM_SSUSB_CTL);
	val &= ~PWR_ON_2ND_BIT;
	writel(val, spm + SPM_SSUSB_CTL);

	ret = readl_poll_timeout_atomic(spm + SPM_PWR_STATUS, tmp,
					!(tmp & SSUSB_STA_MASK) &&
					!(readl(spm + SPM_PWR_STATUS_2ND) & SSUSB_STA_MASK),
					POLL_DELAY_US, POLL_TIMEOUT_US);
	rep_printf("ssusb_off e54=%08x f38=%08x f3c=%08x ret=%d\n",
		   readl(spm + SPM_SSUSB_CTL),
		   readl(spm + SPM_PWR_STATUS),
		   readl(spm + SPM_PWR_STATUS_2ND), ret);
	return ret;
}

static int retire_set(const char *val, const struct kernel_param *kp)
{
	const u32 mask = MEDSYS_STA_MASK | NETSYS_STA_MASK | SSUSB_STA_MASK;
	u32 primary, secondary;
	int ret;

	if (!initialized)
		return -ENODEV;
	if (retired)
		return -EBUSY;
	if (strcmp(val, "1\n") && strcmp(val, "1"))
		return -EINVAL;

	retired = true;
	report_len = 0;
	report_buf[0] = '\0';

	ret = retire_medsys();
	if (ret) {
		rep_printf("RESULT=FAIL_MEDSYS ret=%d\n", ret);
		return ret;
	}
	ret = retire_netsys();
	if (ret) {
		rep_printf("RESULT=FAIL_NETSYS ret=%d\n", ret);
		return ret;
	}
	ret = retire_ssusb();
	if (ret) {
		rep_printf("RESULT=FAIL_SSUSB ret=%d\n", ret);
		return ret;
	}

	primary = readl(spm + SPM_PWR_STATUS);
	secondary = readl(spm + SPM_PWR_STATUS_2ND);
	if ((primary | secondary) & mask) {
		rep_printf("RESULT=FAIL_POWER_STATUS f38=%08x f3c=%08x\n",
			   primary, secondary);
		return -EIO;
	}
	rep_printf("RESULT=RETIRED_OK f38=%08x f3c=%08x\n",
		   primary, secondary);
	return 0;
}

static int report_get(char *buf, const struct kernel_param *kp)
{
	if (!initialized)
		return -ENODEV;
	if (!report_len)
		return scnprintf(buf, PAGE_SIZE, "retired=0\n");
	return scnprintf(buf, PAGE_SIZE, "%s", report_buf);
}

static const struct kernel_param_ops retire_ops = { .set = retire_set };
static const struct kernel_param_ops report_ops = { .get = report_get };
module_param_cb(retire, &retire_ops, NULL, 0200);
module_param_cb(report, &report_ops, NULL, 0444);

static int __init retire_init(void)
{
	spm = ioremap(0x12001000, 0x1000);
	infra = ioremap(0x10001000, 0x1000);
	fe = ioremap(0x15100000, 0x20000);
	if (!spm || !infra || !fe) {
		if (spm) iounmap(spm);
		if (infra) iounmap(infra);
		if (fe) iounmap(fe);
		return -ENOMEM;
	}
	initialized = true;
	return 0;
}

static void __exit retire_exit(void)
{
	initialized = false;
	if (fe) iounmap(fe);
	if (infra) iounmap(infra);
	if (spm) iounmap(spm);
}

module_init(retire_init);
module_exit(retire_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("MT6990 fail-closed MEDSYS/NETSYS/SSUSB retirement before kexec");
