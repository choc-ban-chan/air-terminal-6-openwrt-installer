# Shared FIT profile reader

These project-owned GPL-2.0-only files are the canonical reader for the external
stock loader, installer and RAM extraction utility. OpenWrt sysupgrade uses its
common archive/image checks and does not ship this parser. Parsing uses the
existing libfdt implementation and its retained upstream license notices.

For how the persistent boot loader extracts and prepares the FIT during boot,
see [FIT, Kernel, and DTB Preparation](../README.md#fit-kernel-and-dtb-preparation).

The portable Python reader in installer/fit.py supports the same limited
profile without requiring native host libraries. tests/test-fit-profile.py
compares admission against independently dtc-generated inputs. Hash/signature
metadata is not a mandatory validation gate. Distribution/transfer/readback
checks remain separate.

The kernel may use `none` or `gzip`; the DTB must use `none`. Gzip decoding uses
the zlib-compatible API, checks the gzip CRC/trailer and rejects truncated or
trailing data, including concatenated members. FIT and expanded Image sizes
are independently bounded at 256 MiB. The DTB limit is 1 MiB. The compressed FIT
length determines storage sizing; the expanded Image length determines RAM use.

The qualified kexec binary was built without zlib. Upstream kexec-tools can
decode gzip files when enabled, but its file decoder grows its output without
this loader's explicit bound. The external reader instead inflates once with
zlib, checks the ARM64 Image and passes an ordinary Image to the existing kexec
path. No decompression algorithm is implemented locally.
