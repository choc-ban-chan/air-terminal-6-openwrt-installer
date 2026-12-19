/* SPDX-License-Identifier: GPL-2.0-or-later */
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <unistd.h>
#include <sys/ioctl.h>

static int opened, result, requests, closes;
static int test_open(const char *name, int flags)
{
	assert(name && flags == (O_RDONLY | O_CLOEXEC));
	errno = EACCES;
	return opened;
}

static int test_ioctl(int fd, int cmd, void *arg)
{
	assert(fd == opened && cmd == 1 && !arg);
	requests++;
	errno = EIO;
	return result;
}

static int test_close(int fd)
{
	assert(fd == opened);
	closes++;
	errno = EBADF;
	return -1;
}

#define open test_open
#define ioctl test_ioctl
#define close test_close
#define syscall fixture_syscall
#define reboot fixture_reboot
#include "redir.c"

int main(void)
{
	opened = -1;
	assert(dev_kexec_ioctl(1, NULL) == -1 && errno == EACCES);
	assert(!requests && !closes);
	opened = 0;
	result = -1;
	assert(dev_kexec_ioctl(1, NULL) == -1 && errno == EIO);
	result = 7;
	assert(dev_kexec_ioctl(1, NULL) == 7);
	assert(requests == 2 && closes == 2);
	return 0;
}
