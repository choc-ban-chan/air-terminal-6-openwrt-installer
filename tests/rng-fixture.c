/* SPDX-License-Identifier: BSD-2-Clause */
#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include <sys/random.h>
#include <unistd.h>

ssize_t getrandom(void *buffer, size_t length, unsigned int flags)
{
	static unsigned int calls;
	const char *test = getenv("AIR6_RNG_FIXTURE");
	const unsigned char sample[8] = {1, 2, 3, 4, 5, 6, 7, 8};
	if (!test || length != sizeof(sample)) abort();
	if (++calls == 1) {
		if (flags != GRND_NONBLOCK) abort();
		if (!strcmp(test, "ready")) { memcpy(buffer, sample, length); return (ssize_t)length; }
		if (!strcmp(test, "zero")) { memset(buffer, 0, length); return (ssize_t)length; }
		if (!strcmp(test, "short")) return 3;
		errno = !strcmp(test, "unsupported") ? ENOSYS : EAGAIN;
		return -1;
	}
	if (flags || calls != 2) abort();
	if (!strcmp(test, "wait")) { memcpy(buffer, sample, length); return (ssize_t)length; }
	if (!strcmp(test, "timeout")) { pause(); return pause(); }
	abort();
}
