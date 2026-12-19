/* SPDX-License-Identifier: GPL-2.0-only */
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <string.h>
#include <unistd.h>

static int fault, calls;

static ssize_t test_write(int fd, const void *data, size_t size)
{
	if (!calls++) {
		errno = EINTR;
		return -1;
	}
	if (calls == 2)
		return write(fd, data, 1);
	if (fault == 1)
		return 0;
	if (fault == 2) {
		errno = ENOSPC;
		return -1;
	}
	return write(fd, data, size);
}

static int test_close(int fd)
{
	int status = close(fd);
	return fault == 3 ? -1 : status;
}

#define write test_write
#define close test_close
#include "../loader/src/io.c"
#undef write
#undef close

/* Run in an empty temporary directory. */
int main(void)
{
	char data[5];

	for (fault = 3; fault >= 0; fault--) {
		calls = 0;
		assert(write_file("output", "board", 5, 1) == (fault ? -1 : 0));
		assert(calls == 3);
		if (fault)
			assert(access("output", F_OK) && errno == ENOENT);
	}
	assert(write_file("output", "other", 5, 1) == -1);
	assert(read_file("output", data, sizeof(data)) == 5);
	assert(!memcmp(data, "board", 5));
	return 0;
}
