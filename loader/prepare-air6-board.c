// SPDX-License-Identifier: BSD-2-Clause
// Prepare the verified p44 DTB using the qualified Air6 memory map.
#include <errno.h>
#include <fcntl.h>
#include <libfdt.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/random.h>
#include <sys/time.h>
#include <unistd.h>

#include "qualified-memory-reference.h"

#define FDT_LIMIT (1024 * 1024)

_Alignas(8) static unsigned char board[FDT_LIMIT];
_Alignas(8) static unsigned char result[FDT_LIMIT + 65536];

static int read_input(const char *path, void *buffer, size_t capacity,
                      size_t *length)
{
	FILE *file = fopen(path, "rb");
	if (!file)
		return -1;
	*length = fread(buffer, 1, capacity, file);
	int valid = !ferror(file) && fgetc(file) == EOF && feof(file);
	fclose(file);
	return valid ? 0 : -1;
}

static int copy_node(const void *source, int source_node, void *target,
                     int target_parent)
{
	const char *name = fdt_get_name(source, source_node, NULL);
	int target_node = fdt_add_subnode(target, target_parent, name);
	int property, child, len;

	if (target_node < 0)
		return target_node;
	fdt_for_each_property_offset(property, source, source_node) {
		const void *value = fdt_getprop_by_offset(source, property, &name, &len);
		if (!value || fdt_setprop(target, target_node, name, value, len) < 0)
			return -1;
	}
	if (property != -FDT_ERR_NOTFOUND)
		return property;
	fdt_for_each_subnode(child, source, source_node) {
		int status = copy_node(source, child, target, target_node);
		if (status < 0)
			return status;
	}
	return child == -FDT_ERR_NOTFOUND ? 0 : child;
}

static volatile sig_atomic_t seed_timed_out;

static void mark_seed_timeout(int signum)
{
	(void)signum;
	seed_timed_out = 1;
}

static ssize_t wait_for_seed(uint64_t *seed)
{
	struct sigaction action = { .sa_handler = mark_seed_timeout };
	/* Repeat the alarm to cover its arrival just before getrandom enters. */
	const struct itimerval deadline = {
		.it_value = { .tv_sec = 12 },
		.it_interval = { .tv_usec = 100000 },
	};
	const struct itimerval disarm = { 0 };
	sigset_t alarm_signal;
	ssize_t count = -1;
	int error;

	if (sigemptyset(&action.sa_mask) || sigaction(SIGALRM, &action, NULL) ||
	    sigemptyset(&alarm_signal) || sigaddset(&alarm_signal, SIGALRM) ||
	    sigprocmask(SIG_UNBLOCK, &alarm_signal, NULL) ||
	    setitimer(ITIMER_REAL, &deadline, NULL))
		return -1;

	/* The blocking path lets the stock kernel initialize its own RNG. */
	if (!seed_timed_out)
		count = getrandom(seed, sizeof(*seed), 0);
	error = errno;
	if (setitimer(ITIMER_REAL, &disarm, NULL))
		return -1;
	if (seed_timed_out) {
		errno = ETIMEDOUT;
		return -1;
	}
	errno = error;
	return count;
}

static int make_kaslr_seed(uint64_t *seed)
{
	ssize_t count;
	int waited = 0;

	count = getrandom(seed, sizeof(*seed), GRND_NONBLOCK);
	if (count < 0 && (errno == EAGAIN || errno == EINTR)) {
		waited = 1;
		count = wait_for_seed(seed);
	}
	if (count == sizeof(*seed) && *seed) {
		if (waited)
			fprintf(stderr, "Air6 KASLR seed obtained after kernel RNG wait\n");
		return 0;
	}
	if (count < 0)
		fprintf(stderr, "Air6 KASLR seed unavailable (getrandom errno=%d)\n",
			errno);
	else if (count != sizeof(*seed))
		fprintf(stderr, "Air6 KASLR seed unavailable (getrandom bytes=%zd)\n",
			count);
	else
		fprintf(stderr, "Air6 KASLR seed unavailable (zero result)\n");
	return -1;
}

static int prepare(size_t board_size)
{
	const void *reference = qualified_memory_dtb;
	const char *memory_nodes[] = {"/memory@80000000", "/reserved-memory"};
	uint64_t seed;
	unsigned char rng_seed[32];
	int child, chosen, len;

	if (fdt_check_full(board, board_size) || fdt_totalsize(board) != board_size ||
	    fdt_check_full(reference, qualified_memory_dtb_len) ||
	    fdt_num_mem_rsv(board) != 0 || fdt_num_mem_rsv(reference) != 0 ||
	    fdt_address_cells(board, 0) != 2 || fdt_size_cells(board, 0) != 2)
		return -1;
	fdt_for_each_subnode(child, board, 0) {
		const char *name = fdt_get_name(board, child, NULL);
		if (!strcmp(name, "memory") || !strncmp(name, "memory@", 7) ||
		    !strcmp(name, "reserved-memory"))
			return -1;
	}
	if (child != -FDT_ERR_NOTFOUND || fdt_open_into(board, result, sizeof(result)))
		return -1;
	for (size_t i = 0; i < sizeof(memory_nodes) / sizeof(memory_nodes[0]); ++i) {
		int source_node = fdt_path_offset(reference, memory_nodes[i]);
		if (source_node < 0 || copy_node(reference, source_node, result, 0) < 0)
			return -1;
	}
	chosen = fdt_path_offset(result, "/chosen");
	if (chosen < 0 || fdt_getprop(result, chosen, "kaslr-seed", &len) ||
	    len != -FDT_ERR_NOTFOUND || fdt_getprop(result, chosen, "rng-seed", &len) ||
	    len != -FDT_ERR_NOTFOUND || make_kaslr_seed(&seed) ||
	    getrandom(rng_seed, sizeof(rng_seed), GRND_NONBLOCK) != sizeof(rng_seed) ||
	    !memcmp(rng_seed, (unsigned char[32]){0}, sizeof(rng_seed)) ||
	    fdt_setprop(result, chosen, "rng-seed", rng_seed, sizeof(rng_seed)) ||
	    fdt_setprop_u64(result, chosen, "kaslr-seed", seed) || fdt_pack(result))
		return -1;
	return 0;
}

int main(int argc, char **argv)
{
	size_t board_size;

	if (argc != 3) {
		fprintf(stderr, "usage: prepare-air6-board BOARD OUTPUT\n");
		return 1;
	}
	if (read_input(argv[1], board, sizeof(board), &board_size) || prepare(board_size)) {
		fprintf(stderr, "Air6 board DTB is incompatible\n");
		return 1;
	}
	int fd = open(argv[2], O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
	if (fd < 0) {
		perror(argv[2]);
		return 1;
	}
	size_t size = fdt_totalsize(result);
	ssize_t written = write(fd, result, size);
	int closed = close(fd);
	if (written != (ssize_t)size || closed) {
		unlink(argv[2]);
		fprintf(stderr, "could not write prepared Air6 DTB\n");
		return 1;
	}
	return 0;
}
