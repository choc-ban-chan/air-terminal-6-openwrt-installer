/* SPDX-License-Identifier: GPL-2.0-only */
#include "air6.h"
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

void error(const char *message)
{
	fprintf(stderr, "Air6: %s\n", message);
}

ssize_t read_file(const char *path, void *buffer, size_t capacity)
{
	int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
	size_t used = 0;
	ssize_t count;
	char extra;
	if (fd < 0)
		return -1;
	while (used < capacity) {
		count = read(fd, (char *)buffer + used, capacity - used);
		if (count < 0 && errno == EINTR)
			continue;
		if (count < 0)
			goto failed;
		if (!count)
			break;
		used += (size_t)count;
	}
	do {
		count = read(fd, &extra, 1);
	} while (count < 0 && errno == EINTR);
	if (count != 0)
		goto failed;
	if (close(fd))
		return -1;
	return (ssize_t)used;
failed:
	close(fd);
	return -1;
}

int write_file(const char *path, const void *buffer, size_t size, int exclusive)
{
	int flags = O_WRONLY | O_CLOEXEC | O_NOFOLLOW;
	if (exclusive)
		flags |= O_CREAT | O_EXCL;
	int fd = open(path, flags, 0600);
	if (fd < 0)
		return -1;
	size_t used = 0;
	while (used < size) {
		ssize_t count = write(fd, (const char *)buffer + used, size - used);
		if (count < 0 && errno == EINTR)
			continue;
		if (count <= 0) {
			close(fd);
			if (exclusive)
				unlink(path);
			return -1;
		}
		used += (size_t)count;
	}
	if (!close(fd))
		return 0;
	if (exclusive)
		unlink(path);
	return -1;
}

static int run(const char *const args[], char *buffer, size_t capacity)
{
	int pipes[2], status;
	if (buffer && pipe(pipes))
		return -1;
	pid_t child = fork();
	if (child < 0) {
		if (buffer) { close(pipes[0]); close(pipes[1]); }
		return -1;
	}
	if (!child) {
		if (buffer) {
			close(pipes[0]);
			if (dup2(pipes[1], STDOUT_FILENO) < 0)
				_exit(127);
			close(pipes[1]);
		}
		execvp(args[0], (char *const *)args);
		_exit(127);
	}
	int valid = 1;
	struct timespec started;
	if (buffer && clock_gettime(CLOCK_MONOTONIC, &started)) {
		kill(child, SIGKILL); valid = 0;
	}
	if (buffer) {
		close(pipes[1]);
		size_t used = 0;
		char discard[256];
		for (;;) {
			struct timespec now;
			if (!valid || clock_gettime(CLOCK_MONOTONIC, &now)) { valid = 0; break; }
			long remaining = 2000 - (now.tv_sec - started.tv_sec) * 1000 -
				(now.tv_nsec - started.tv_nsec) / 1000000;
			struct pollfd ready = { .fd = pipes[0], .events = POLLIN };
			if (remaining <= 0) { valid = 0; break; }
			int available = poll(&ready, 1, (int)remaining);
			if (available < 0 && errno == EINTR) continue;
			if (available <= 0) { valid = 0; break; }
			ssize_t n = read(pipes[0], discard, sizeof(discard));
			if (n < 0 && errno == EINTR)
				continue;
			if (n < 0) valid = 0;
			if (n <= 0) break;
			if (used + (size_t)n >= capacity) { valid = 0; continue; }
			memcpy(buffer + used, discard, (size_t)n);
			used += (size_t)n;
		}
		buffer[used] = 0;
		close(pipes[0]);
		/* The RPC must also exit within its deadline after closing stdout. */
		for (;;) {
			pid_t result = waitpid(child, &status, WNOHANG);
			if (result == child)
				return valid && WIFEXITED(status) && !WEXITSTATUS(status) ? 0 : -1;
			if (result < 0 && errno != EINTR) return -1;
			struct timespec now;
			if (!valid || clock_gettime(CLOCK_MONOTONIC, &now) ||
			    (now.tv_sec - started.tv_sec) * 1000000000LL + now.tv_nsec - started.tv_nsec >= 2000000000LL) {
				kill(child, SIGKILL); valid = 0; break;
			}
			const struct timespec interval = { .tv_nsec = 10000000 };
			nanosleep(&interval, NULL);
		}
	}
	while (waitpid(child, &status, 0) < 0)
		if (errno != EINTR)
			return -1;
	return valid && WIFEXITED(status) && WEXITSTATUS(status) == 0 ? 0 : -1;
}

int command(const char *const args[]) { return run(args, NULL, 0); }
int output(const char *const args[], char *buffer, size_t capacity)
{
	return run(args, buffer, capacity);
}
