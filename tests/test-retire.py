#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run the actual retirement callbacks against host-only C stubs."""
import pathlib
import subprocess
import sys

source = pathlib.Path(sys.argv[1]).read_text()
start = source.index("static int retire_medsys(void)")
end = source.index("\nstatic int report_get", start)
# Remove only the hardware implementations for this control flow test.
smc_prefix = source[start:source.index("\n\tfor (i = 0; i < 5; i++)", start)]
setter = source[source.index("static int retire_set", start):end]
stub = r"""
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#define EREMOTEIO 121
#define SPM_PWR_STATUS 0
#define SPM_PWR_STATUS_2ND 1
#define MEDSYS_STA_MASK (1U << 20)
#define NETSYS_STA_MASK (1U << 21)
#define SSUSB_STA_MASK (1U << 18)
typedef unsigned int u32;
struct kernel_param { int unused; };
struct arm_smccc_res { unsigned long a0; };
static bool initialized = true, retired;
static int report_len, smc_calls, fail_call;
static u32 status[2];
static u32 readl(u32 *reg) { return *reg; }
static u32 *spm = status;
static char report_buf[2048];
static void rep_printf(const char *fmt, ...) { (void)fmt; }
#define arm_smccc_smc(id, op, a, b, c, d, e, f, res) \
    ((void)(id), (void)(op), (void)(a), (void)(b), (void)(c), (void)(d), \
     (void)(e), (void)(f), (res)->a0 = (++smc_calls == fail_call ? 1 : 0))
static int retire_netsys(void) { return 0; }
static int retire_ssusb(void) { return 0; }
"""
main = r"""
int main(int argc, char **argv) {
    struct kernel_param unused = {0};
    if (argc == 2) {
        if (strcmp(argv[1], "smc-first") == 0)
            fail_call = 1;
        else if (strcmp(argv[1], "smc-second") == 0)
            fail_call = 2;
        else if (strcmp(argv[1], "power-status") == 0)
            status[1] = SSUSB_STA_MASK;
        else if (strcmp(argv[1], "success") != 0)
            return 2;
        return retire_set("1", &unused) == 0 ? 0 : 1;
    }
    for (fail_call = 1; fail_call <= 2; fail_call++) {
        retired = false;
        smc_calls = 0;
        if (retire_set("1", &unused) == 0 || smc_calls != fail_call) {
            fprintf(stderr, "SMC failure %d did not stop retirement\n", fail_call);
            return 1;
        }
    }
    retired = false;
    status[1] = SSUSB_STA_MASK;
    if (retire_set("1", &unused) == 0) {
        fprintf(stderr, "Secondary power status allowed retirement\n");
        return 1;
    }
    retired = false;
    status[1] = 0;
    if (retire_set("1", &unused) != 0)
        return 1;
    puts("PASS retirement control flow: both SMC failures, final power mismatch, all-off");
    return 0;
}
"""
output = pathlib.Path(sys.argv[2]).resolve()
c = output.with_suffix(".c")
try:
    c.write_text(stub + smc_prefix + "\nreturn 0;\n}\n" + setter + main)
    subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                    "-Wno-unused-variable", "-Wno-unused-parameter", str(c), "-o", str(output)], check=True)
    subprocess.run([str(output)], check=True)
finally:
    c.unlink(missing_ok=True)
