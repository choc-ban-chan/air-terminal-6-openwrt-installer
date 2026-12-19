/* SPDX-License-Identifier: GPL-2.0-only */
#include "air6.h"
#include <libfdt.h>

int main(int argc, char **argv)
{
	_Alignas(8) static unsigned char board[FDT_LIMIT + 65536];
	char census[8192];
	if (argc != 4) {
		error("usage: air6-fdt-reserve INPUT OUTPUT RANGES");
		return 1;
	}
	ssize_t size = read_file(argv[1], board, sizeof(board));
	ssize_t length = read_file(argv[3], census, sizeof(census) - 1);
	if (size < 0 || length < 0 || fdt_check_full(board, (size_t)size) || fdt_totalsize(board) != size)
		goto failed;
	census[length] = 0;
	if (reserve_fdt(board, sizeof(board), census) ||
	    write_file(argv[2], board, fdt_totalsize(board), 1))
		goto failed;
	return 0;
failed:
	error("MDMA reservations refused");
	return 1;
}
