/* SPDX-License-Identifier: GPL-2.0-only */
#include "stream-hash.h"
#include "../loader/src/stock-release.h"
#include <arpa/inet.h>
#include <errno.h>
#include <endian.h>
#include <dirent.h>
#include <fcntl.h>
#include <inttypes.h>
#include <linux/fs.h>
#include <linux/blkpg.h>
#include <linux/loop.h>
#include <netinet/in.h>
#include <signal.h>
#include <regex.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/syscall.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <sys/wait.h>
#include <unistd.h>

#define CHUNK (1024 * 1024)
#define DISK "/dev/mmcblk0"
static unsigned char buffer[CHUNK];
static struct sockaddr_in peer;
static const char *token;
static char directory[512], view[600];
static bool authorized, kernel_invalidated;
static int kernel_target(int flags, uint64_t *size);
static const char *current_id;
static bool view_mounted;
static int overlay_fd = -1;
static void text_file(const char *path, char *value, size_t capacity);
static uint64_t overlay_boundary(unsigned int part);
static uint32_t crc32_bytes(const unsigned char *data, size_t length)
{
	uint32_t crc = UINT32_MAX;
	for (size_t i = 0; i < length; i++) {
		crc ^= data[i];
		for (unsigned int b = 0; b < 8; b++) crc = (crc >> 1) ^ (0xedb88320U & (0U - (crc & 1)));
	}
	return ~crc;
}

/* Close views before unmounting on failure, including an open FOTA file. */
static void close_view_descriptors(void)
{
    if (!view[0]) return;
    DIR *fds = opendir("/proc/self/fd");
    if (!fds) return;
    struct dirent *entry;
    size_t prefix = strlen(view);
    while ((entry = readdir(fds))) {
        char *end;
        long number = strtol(entry->d_name, &end, 10);
        if (*end || number < 0 || number > 1048576) continue;
        char path[64], target[2048];
        snprintf(path, sizeof(path), "/proc/self/fd/%ld", number);
        ssize_t n = readlink(path, target, sizeof(target) - 1);
        if (n < 0) continue;
        target[n] = 0;
        if (!strncmp(target, view, prefix) && (!target[prefix] || target[prefix] == '/')) close((int)number);
    }
    closedir(fds);
}

static void fail(const char *message)
{
	close_view_descriptors();
	if (view_mounted) { umount(view); view_mounted = false; }
	if (overlay_fd >= 0) { ioctl(overlay_fd, LOOP_CLR_FD, 0); close(overlay_fd); overlay_fd = -1; }
	if (current_id) {
		int fd = socket(AF_INET, SOCK_STREAM, 0);
		if (fd >= 0 && !connect(fd, (struct sockaddr *)&peer, sizeof(peer))) {
			char header[1024];
			int n = snprintf(header, sizeof(header), "POST /result/%s HTTP/1.0\r\nAuthorization: Bearer %s\r\nContent-Length: 0\r\nX-Air6-Status: %s\r\n\r\n", current_id, token, message);
			if (n > 0 && (size_t)n < sizeof(header)) { ssize_t ignored = write(fd, header, (size_t)n); (void)ignored; }
		}
		if (fd >= 0) close(fd);
	}
	fprintf(stderr, "Air6 device agent: %s\n", message);
	exit(1);
}
static uint64_t number(const char *s)
{
	char *end; errno = 0;
	unsigned long long n = strtoull(s, &end, 10);
	if (!*s || *s == '-' || *end || errno) fail("invalid protocol integer");
	return n;
}
static void transfer(int fd, void *data, size_t size, bool writing)
{
	unsigned char *p = data;
	while (size) {
		ssize_t n = writing ? write(fd, p, size) : read(fd, p, size);
		if (n < 0 && errno == EINTR) continue;
		if (n <= 0) fail("short stream");
		p += n; size -= (size_t)n;
	}
}
static void hex_digest(struct hash *h, char hex[65])
{
	unsigned char out[32]; hash_finish(h, out);
	for (size_t i = 0; i < 32; i++) snprintf(hex + 2 * i, 3, "%02x", out[i]);
}
static void extent_hash(int fd, uint64_t offset, uint64_t size, char hex[65])
{
	struct hash h = hash_initial();
	if (lseek(fd, (off_t)offset, SEEK_SET) < 0) fail("seek failed");
	while (size) {
		size_t n = size < CHUNK ? (size_t)size : CHUNK;
		transfer(fd, buffer, n, false); hash_update(&h, buffer, n); size -= n;
	}
	hex_digest(&h, hex);
}
static int connect_peer(void)
{
	int fd = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
	struct timeval timeout = { .tv_sec = 660 };
	if (fd < 0 || setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) ||
	    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout)) ||
	    connect(fd, (struct sockaddr *)&peer, sizeof(peer))) fail("PC connection failed");
	return fd;
}
static uint64_t response_header(int fd)
{
	char header[8192]; size_t n = 0;
	while (n < sizeof(header) - 1) {
		transfer(fd, header + n, 1, false); n++; header[n] = 0;
		if (n >= 4 && !memcmp(header + n - 4, "\r\n\r\n", 4)) break;
	}
	if (n == sizeof(header) - 1 || strncmp(header, "HTTP/1.0 200 ", 13)) fail("PC rejected request");
	char *length = strcasestr(header, "\r\nContent-Length: ");
	if (!length) fail("missing content length");
	length += 18;
	char *end = strstr(length, "\r\n");
	if (!end) fail("invalid HTTP header");
	*end = 0;
	return number(length);
}
static int get(const char *path, uint64_t *length)
{
	int fd = connect_peer(); char request[1024];
	int n = snprintf(request, sizeof(request),
		"GET %s HTTP/1.0\r\nHost: air6-installer\r\nAuthorization: Bearer %s\r\n\r\n", path, token);
	if (n < 0 || (size_t)n >= sizeof(request)) fail("request too long");
	transfer(fd, request, (size_t)n, true);
	*length = response_header(fd); return fd;
}
/* Count completed writes and discards, including writes via the whole disk.
 * A quiet counter is not proof that user_data is unchanged before resizing. */
static uint64_t writes(const char *path)
{
	char stats[512];
	uint64_t count, discarded = 0;
	text_file(path, stats, sizeof(stats));
	if (sscanf(stats, "%*u %*u %*u %*u %" SCNu64 " %*u %*u %*u %*u %*u %*u %" SCNu64,
		   &count, &discarded) < 1) fail("block accounting unavailable");
	return count + discarded;
}

static void result(const char *id, const char *status, int source, uint64_t offset,
		   uint64_t size, const char *memory)
{
	char digest[65], header[1024], stats[128] = "";
	struct hash hash = hash_initial();
	struct stat st;
	uint64_t before = 0;
	if (source >= 0) {
		if (fstat(source, &st) || lseek(source, (off_t)offset, SEEK_SET) < 0) fail("source unavailable");
		if (S_ISBLK(st.st_mode)) {
			snprintf(stats, sizeof(stats), "/sys/dev/block/%u:%u/stat", major(st.st_rdev), minor(st.st_rdev));
			before = writes(stats) + writes("/sys/class/block/mmcblk0/stat");
		}
	}
	int fd = connect_peer();
	int n = snprintf(header, sizeof(header),
		"POST /result/%s HTTP/1.0\r\nHost: air6-installer\r\nAuthorization: Bearer %s\r\n"
		"Content-Length: %" PRIu64 "\r\nX-Air6-Status: %s\r\n\r\n",
		id, token, size + 64, status);
	if (n < 0 || (size_t)n >= sizeof(header)) fail("result header too long");
	transfer(fd, header, (size_t)n, true);
	while (size) {
		size_t count = size < CHUNK ? (size_t)size : CHUNK;
		void *data = buffer;
		if (source >= 0) transfer(source, buffer, count, false);
		else { data = (void *)memory; memory += count; }
		hash_update(&hash, data, count);
		transfer(fd, data, count, true);
		size -= count;
	}
	if (*stats && before != writes(stats) + writes("/sys/class/block/mmcblk0/stat"))
		fail("source changed while sending");
	/* The last 64 body bytes are ASCII hex, outside the hashed payload. */
	hex_digest(&hash, digest);
	transfer(fd, digest, 64, true);
	if (response_header(fd)) fail("unexpected result body");
	close(fd);
}
static void block_path(const char *suffix, char path[640])
{
	char sysfs[128], number_text[64];
	snprintf(sysfs, sizeof(sysfs), "/sys/class/block/mmcblk0%s/dev", suffix);
	text_file(sysfs, number_text, sizeof(number_text));
	unsigned int a, b;
	if (sscanf(number_text, "%u:%u", &a, &b) != 2) fail("invalid public device number");
	snprintf(path, 640, "%s/mmcblk0%s", directory, suffix);
	struct stat st; dev_t dev = makedev(a, b);
	if (!lstat(path, &st)) {
		if (!S_ISBLK(st.st_mode) || st.st_uid) fail("unsafe private block node");
		if (st.st_rdev == dev) return;
		if (unlink(path)) fail("stale private block node");
	} else if (errno != ENOENT) fail("private block node lookup failed");
	if (mknod(path, S_IFBLK | 0600, dev)) fail("private block node creation failed");
}
static void partition_path(unsigned int part, char path[640])
{
	char suffix[32] = "";
	if (part > 128) fail("invalid partition");
	if (part) snprintf(suffix, sizeof(suffix), "p%u", part);
	block_path(suffix, path);
}

/* Boot areas have no write command and no partition-number aliases. */
static int boot_area(const char *name)
{
	if (strcmp(name, "boot0") && strcmp(name, "boot1")) fail("invalid boot area");
	char path[640];
	block_path(name, path);
	int fd = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
	uint64_t bytes;
	if (fd < 0 || ioctl(fd, BLKGETSIZE64, &bytes) || bytes != 4 * CHUNK)
		fail("unexpected boot area size");
	return fd;
}

static int device(unsigned int part, int flags, uint64_t *size)
{
	char name[640]; partition_path(part, name);
	int fd = open(name, flags | O_NOFOLLOW | O_CLOEXEC);
	struct stat info;
	if (fd < 0 || fstat(fd, &info) || !S_ISBLK(info.st_mode) || ioctl(fd, BLKGETSIZE64, size))
		fail("expected eMMC block device");
	return fd;
}
static bool gpt_entry(unsigned int part, uint64_t *start, uint64_t *sectors, char name[73])
{
	unsigned char header[512], entries[16384]; uint64_t total, first, last, array;
	uint32_t crc, bytes, count, width, checksum;
	int fd = device(0, O_RDONLY, &total);
	if (part < 1 || part > 128 || pread(fd, header, sizeof(header), 512) != sizeof(header) ||
	    memcmp(header, "EFI PART", 8)) fail("GPT header unavailable");
	memcpy(&bytes, header + 12, 4); memcpy(&crc, header + 16, 4); memset(header + 16, 0, 4);
	memcpy(&array, header + 72, 8); memcpy(&count, header + 80, 4); memcpy(&width, header + 84, 4);
	memcpy(&checksum, header + 88, 4);
	if (bytes != 92 || array != 2 || count != 128 || width != 128 || crc32_bytes(header, bytes) != crc ||
	    pread(fd, entries, sizeof(entries), 1024) != sizeof(entries) || crc32_bytes(entries, sizeof(entries)) != checksum)
		fail("GPT checksum or geometry differs");
	close(fd);
	const unsigned char *entry = entries + (part - 1) * 128;
	if (!memcmp(entry, (unsigned char[16]){0}, 16)) return false;
	memcpy(&first, entry + 32, 8); memcpy(&last, entry + 40, 8);
	if (first > last || last >= total / 512) fail("invalid GPT partition extent");
	*start = first; *sectors = last - first + 1;
	for (size_t i = 0; i < 36; i++) {
		if (entry[57 + 2 * i]) fail("unsupported GPT label encoding");
		name[i] = (char)entry[56 + 2 * i];
	}
	name[36] = 0;
	return true;
}
static void refresh_partitions(int disk, char answer[1024])
{
	if (!authorized) fail("partition refresh is not authorized");
	if (!ioctl(disk, BLKRRPART)) { strcpy(answer, "BLKRRPART"); return; }
	if (errno != EBUSY) fail("partition reread failed");
	struct blkpg_partition parts[4] = {{0}}; bool present[4];
	const char *labels[4] = {"user_data", "openwrt_kernel", "openwrt_rootfs", "openwrt_data"};
	for (size_t i = 0; i < 4; i++) {
		uint64_t start, sectors; char name[73];
		present[i] = gpt_entry(43 + (unsigned int)i, &start, &sectors, name);
		if (!present[i]) { if (!i) fail("p43 is absent"); continue; }
		if (strcmp(name, labels[i]) || start > INT64_MAX / 512 || sectors > INT64_MAX / 512)
			fail("unsupported mutable partition layout");
		parts[i].pno = 43 + (int)i; parts[i].start = (long long)start * 512; parts[i].length = (long long)sectors * 512;
	}
	if (present[1] != present[2] || (present[3] && !present[2])) fail("incomplete p44/p45 layout");
	if (present[1] && (parts[0].start + parts[0].length != parts[1].start ||
	    parts[1].length < 4096 || parts[1].length % 4096 ||
	    parts[1].start % 4096 || parts[1].start + parts[1].length != parts[2].start ||
	    (present[3] && parts[2].start + parts[2].length != parts[3].start)))
		fail("invalid p43/p44/p45 split");
	/* Keep every protected partition, including the mounted p39, registered. */
	for (int i = 3; i >= 1; i--) {
		struct blkpg_partition part = {.pno = 43 + i};
		struct blkpg_ioctl_arg arg = {.op = BLKPG_DEL_PARTITION, .datalen = sizeof(part), .data = &part};
		if (ioctl(disk, BLKPG, &arg) && errno != ENXIO && errno != ENOENT) fail("mutable partition removal failed");
	}
	for (size_t i = 0; i < 4; i++) {
		if (!present[i]) continue;
		struct blkpg_ioctl_arg arg = {.op = i ? BLKPG_ADD_PARTITION : BLKPG_RESIZE_PARTITION,
			.datalen = sizeof(parts[i]), .data = &parts[i]};
		if (ioctl(disk, BLKPG, &arg)) fail("selective partition update failed");
	}
	strcpy(answer, "BLKPG");
}
static void text_file(const char *path, char *value, size_t capacity)
{
	int fd = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
	if (fd < 0) fail("required stock identity unavailable");
	ssize_t n = read(fd, value, capacity - 1);
	if (n <= 0 || (size_t)n >= capacity - 1) fail("invalid stock identity length");
	value[n] = 0; close(fd);
}
static bool mount_option(const char *options, const char *wanted)
{
	size_t length = strlen(wanted);
	for (const char *p = options; p && *p; p = strchr(p, ',')) {
		if (*p == ',') p++;
		if (!strncmp(p, wanted, length) && (!p[length] || p[length] == ',')) return true;
	}
	return false;
}
static dev_t mounted_backing(unsigned int a, unsigned int b)
{
	if (a != 7) return 0;
	char node[64]; snprintf(node, sizeof(node), "mounted-loop%u", b);
	if (mknod(node, S_IFBLK | 0600, makedev(a, b)) && errno != EEXIST) fail("mounted loop node failed");
	int fd = open(node, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
	struct loop_info64 info;
	if (fd < 0 || ioctl(fd, LOOP_GET_STATUS64, &info)) fail("mounted loop identity unavailable");
	close(fd);
	return (dev_t)info.lo_rdevice;
}
struct stock_identity {
	char stock[128], kernel[128], slot;
};
static void version_text(const char *path, char *out, size_t capacity)
{
	text_file(path, out, capacity);
	size_t n = strlen(out);
	if (n && out[n - 1] == '\n') out[--n] = 0;
	if (!n) fail("missing stock version");
	/* Keep version fields safe to include verbatim in the info response. */
	for (size_t i = 0; i < n; i++)
		if (out[i] < ' ' || out[i] > '~' || out[i] == '"' || out[i] == '\\')
			fail("unsupported stock version text");
}
static void guard(struct stock_identity *identity)
{
	char value[65536];
	version_text("/etc/knos-config/INPUT_VERSION", identity->stock, sizeof(identity->stock));
	version_text("/proc/sys/kernel/osrelease", identity->kernel, sizeof(identity->kernel));
	if (!stock_release(identity->kernel)) fail("requires stock Linux 5.4");
	text_file("/proc/1/comm", value, sizeof(value));
	if (strcmp(value, "sh\n") && strcmp(value, "ash\n")) fail("requires PID 1 early shell");
	text_file("/proc/cmdline", value, sizeof(value));
	unsigned int slots = 0, roots = 0;
	char slot_id = 0, root_slot = 0;
	bool stock_init = false, shell_init = false;
	char *save, *arg = strtok_r(value, " \t\n", &save);
	for (; arg; arg = strtok_r(NULL, " \t\n", &save)) {
		if (!strncmp(arg, "bootslot=", 9)) {
			if (!strcmp(arg, "bootslot=a")) slot_id = 'a';
			else if (!strcmp(arg, "bootslot=b")) slot_id = 'b';
			else fail("requires Slot A or Slot B");
			slots++;
		}
		if (!strncmp(arg, "root=", 5)) {
			if (!strcmp(arg, "root=" DISK "p26")) root_slot = 'a';
			else if (!strcmp(arg, "root=" DISK "p39")) root_slot = 'b';
			else fail("requires stock A or B root");
			roots++;
		}
		if (!strncmp(arg, "init=", 5)) {
			if (!strcmp(arg, "init=/etc/preinit") && !stock_init && !shell_init)
				stock_init = true;
			else if (!strcmp(arg, "init=/bin/sh") && !shell_init)
				shell_init = true;
			else
				fail("requires one init=/bin/sh after optional stock init");
		}
	}
	if (slots != 1 || roots != 1 || slot_id != root_slot || !shell_init) fail("ambiguous stock boot arguments");
	text_file("/proc/self/mountinfo", value, sizeof(value));
	identity->slot = slot_id;
	dev_t protected[8] = {0}; unsigned int parts[8] = {39, 43, 26, 44, 45, 46, 25, 38};
	for (size_t i = 0; i < 8; i++) {
		char sysfs[128], name[640]; struct stat st;
		snprintf(sysfs, sizeof(sysfs), "/sys/class/block/mmcblk0p%u/dev", parts[i]);
		if (stat(sysfs, &st) && i >= 2 && errno == ENOENT) continue;
		partition_path(parts[i], name);
		if (stat(name, &st) || !S_ISBLK(st.st_mode)) fail("missing stock partition");
		protected[i] = st.st_rdev;
	}
	unsigned int root_mounts = 0;
	size_t root_idx = (slot_id == 'a') ? 2 : 0;
	for (char *line = strtok_r(value, "\n", &save); line; line = strtok_r(NULL, "\n", &save)) {
		unsigned int a, b; char root[512], target[512], options[512], type[64], source[512], super[512];
		char *separator = strstr(line, " - ");
		if (!separator || sscanf(line, "%*u %*u %u:%u %511s %511s %511s", &a, &b, root, target, options) != 5 ||
		    sscanf(separator + 3, "%63s %511s %511s", type, source, super) != 3) fail("invalid mountinfo");
		if (!strcmp(target, "/") && !strcmp(type, "overlay")) fail("early shell root is an overlay");
		dev_t dev = makedev(a, b), backing = mounted_backing(a, b);
		for (size_t i = 0; i < 8; i++) {
			if (protected[i] && backing == protected[i]) fail("protected partition has a mounted loop view");
			if (!protected[i] || dev != protected[i]) continue;
			if (i != root_idx || strcmp(root, "/") || strcmp(target, "/") || strcmp(type, "squashfs") ||
			    !mount_option(options, "ro") || mount_option(options, "rw") ||
			    !mount_option(super, "ro") || mount_option(super, "rw") || ++root_mounts != 1)
				fail("unsafe protected partition mount");
		}
	}
	if (root_mounts != 1) fail("missing read-only stock root mount");
}
static int run(char *const args[])
{
	pid_t pid = fork(); int status;
	if (pid < 0) fail("fork failed");
	if (!pid) { execv(args[0], args); _exit(127); }
	while (waitpid(pid, &status, 0) < 0) if (errno != EINTR) fail("wait failed");
	return WIFEXITED(status) ? WEXITSTATUS(status) : 255;
}
static void fetch(const char *resource, const char *name, uint64_t expected, const char *digest)
{
	char path[128]; snprintf(path, sizeof(path), "/blob/%s", resource);
	uint64_t length; int input = get(path, &length);
	if (length != expected) fail("download size differs");
	int fd = open(name, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0700);
	if (fd < 0) fail("staging file already exists");
	struct hash h = hash_initial();
	while (length) {
		size_t n = length < CHUNK ? (size_t)length : CHUNK;
		transfer(input, buffer, n, false); transfer(fd, buffer, n, true);
		hash_update(&h, buffer, n); length -= n;
	}
	char actual[65]; hex_digest(&h, actual);
	if (fsync(fd) || close(fd) || strcmp(actual, digest)) fail("staging digest differs");
	close(input);
}
static void check_fit(const char *path, uint64_t capacity)
{
 char bytes[32];snprintf(bytes,sizeof(bytes),"%" PRIu64,capacity);
 char *args[]={"./kit/usr/libexec/air6-boot/air6-fit",(char *)path,bytes,NULL};
 if(run(args)) fail("unsupported or malformed FIT payload");
}

static void commit_extent(int fd, int input, uint64_t received, uint64_t offset,
			  uint64_t length, const char *expected, char actual[65])
{
	if (received != length || lseek(fd, (off_t)offset, SEEK_SET) < 0) fail("invalid write stream");
	struct hash h = hash_initial(); uint64_t left = length;
	while (left) {
		size_t n = left < CHUNK ? (size_t)left : CHUNK;
		transfer(input, buffer, n, false); hash_update(&h, buffer, n);
		transfer(fd, buffer, n, true); left -= n;
	}
	close(input); hex_digest(&h, actual);
	if (fsync(fd) || strcmp(actual, expected)) fail("write digest or flush failed; inspect before recovery");
	extent_hash(fd, offset, length, actual);
	if (strcmp(actual, expected)) fail("readback digest differs; rollback required");
	close(fd);
}

/* guard() has already verified the PID 1 shell and read-only stock root. */
static void require_recovery_shell(const struct stock_identity *id)
{
	if (id->slot == 'b' && stock_release(id->kernel))
		return;
	if (id->slot != 'a')
		fail("unsupported stock recovery shell");
}

static void require_preferred_root(const struct stock_identity *id)
{
	uint64_t size;
	unsigned char record[20];
	int misc = device(1, O_RDONLY, &size);
	unsigned int active = id->slot == 'a' ? 12 : 17;
	unsigned int other = id->slot == 'a' ? 17 : 12;
	if (pread(misc, record, sizeof(record), 2048) != sizeof(record) ||
	    memcmp(record, "\0\0\0\0BCAB\1\2\0\0", 12) || record[active] != 15 ||
	    record[other] != 14 || record[active + 1] >= 3 || record[other + 1] > 3 ||
	    record[14] != 1 || record[19] != 1 || record[15] || record[16])
		fail("unsafe recovery boot control");
	close(misc);
}

/* Keep full partition recovery separate from the overlay and payload writers. */
static void restore_part(const struct stock_identity *id, char **fields, char actual[65])
{
	uint64_t part = number(fields[2]), length = number(fields[3]), size, start, sectors;
	const char *label = NULL;
	if (!authorized) fail("verified early root required");
	if (id->slot == 'a' && part == 38) label = "boot_b";
	if (id->slot == 'a' && part == 39) label = "rootfs_b";
	if (id->slot == 'b' && part == 25) label = "boot_a";
	if (id->slot == 'b' && part == 26) label = "rootfs_a";
	if (part == 43) label = "user_data";
	char name[73], before[65];
	if (!label || !gpt_entry(part, &start, &sectors, name) || strcmp(label, name) ||
	    !length || length % 4096 || length / 512 != sectors)
		fail("unsupported recovery target");
	require_recovery_shell(id);
	require_preferred_root(id);
	int fd = device(part, O_RDWR | O_EXCL, &size);
	if (length != size) fail("expected full recovery image");
	extent_hash(fd, 0, size, before);
	if (strcmp(before, fields[4]) || !strcmp(before, fields[5])) fail("recheck recovery target");
	char path[128];
	snprintf(path, sizeof(path), "/blob/%s", fields[6]);
	uint64_t received;
	int input = get(path, &received);
	commit_extent(fd, input, received, 0, length, fields[5], actual);
}

static void write_device(unsigned int part, uint64_t offset, uint64_t length,
			 const char *resource, const char *expected, char actual[65], bool restore39)
{
	if (!authorized || (part != 0 && part != 39 && part != 43 && part != 44 && part != 45))
		fail("write is not authorized");
	uint64_t size; int fd = device(part, O_RDWR, &size);
    if(part==44 || part==45) {uint64_t checked;int target=kernel_target(O_RDONLY,&checked);close(target);}
	if (part == 43 && (offset || length != size)) fail("p43 requires a full image");
	if (offset > size || length > size - offset || !length) fail("write extent outside partition");
	if ((part == 44 || part == 45) && !kernel_invalidated) fail("kernel must be invalidated before payload updates");
	if (part == 39 && (!restore39 || offset % 65536 || offset < 65536 || length != size - offset))
		fail("p39 writes require an authenticated overlay-only restore");
	if (!part && (length != 512 || (offset != 512 && offset != 12 * 512 && offset != 13 * 512 &&
	    offset != size - 512 && offset != size - 23 * 512 && offset != size - 22 * 512)))
		fail("write outside six GPT sectors");
	char path[128]; snprintf(path, sizeof(path), "/blob/%s", resource);
	uint64_t received; int input;
 if(part==44) {
  struct stat payload;
  if(offset || stat("kernel.fit",&payload) || !S_ISREG(payload.st_mode) || (uint64_t)payload.st_size!=length)
   fail("kernel write must match the prevalidated staged FIT");
  char staged[65];int source=open("kernel.fit",O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
  if(source<0) fail("staged FIT unavailable");
  extent_hash(source,0,length,staged);close(source);
  if(strcmp(staged,expected)) fail("staged FIT digest differs");
  check_fit("kernel.fit",size);
  input=open("kernel.fit",O_RDONLY|O_NOFOLLOW|O_CLOEXEC);received=length;
  if(input<0) fail("staged FIT open failed");
 } else { input=get(path,&received); }
	commit_extent(fd, input, received, offset, length, expected, actual);
    if (part == 44) kernel_invalidated = false;
}
static uint64_t overlay_boundary(unsigned int part)
{
	uint64_t size; int source = device(part, O_RDONLY, &size);
	unsigned char header[96]; transfer(source, header, sizeof(header), false);
	if (memcmp(header, "hsqs", 4)) fail("p39 lacks SquashFS prefix");
	uint64_t used; memcpy(&used, header + 40, 8);
	if (used < 96 || used >= size) fail("invalid SquashFS extent");
	uint64_t found = 0;
	for (uint64_t at = (used + 65535) & ~UINT64_C(65535); at + 2048 < size; at += 65536) {
		if (pread(source, buffer, 1024, (off_t)(at + 1024)) != 1024) fail("short overlay probe");
		if (buffer[56] == 0x53 && buffer[57] == 0xef) {
			uint32_t blocks, shift; memcpy(&blocks, buffer + 4, 4); memcpy(&shift, buffer + 24, 4);
			if (shift <= 6 && blocks && ((uint64_t)blocks << (10 + shift)) <= size - at) {
				if (found) fail("ambiguous ext4 overlay");
				found = at;
			}
		}
	}
	if (!found) fail("no aligned ext4 overlay");
	close(source);
	return found;
}
static int overlay_loop(unsigned int part, bool writable)
{
	uint64_t found = overlay_boundary(part), size;
	if (mknod("loop-control", S_IFCHR | 0600, makedev(10, 237)) && errno != EEXIST) fail("loop control node failed");
	int control = open("loop-control", O_RDWR | O_CLOEXEC);
	int n = control < 0 ? -1 : ioctl(control, LOOP_CTL_GET_FREE);
	if (n < 0) fail("loop device unavailable");
	close(control);
	char name[64]; snprintf(name, sizeof(name), "loop%d", n);
	if (mknod(name, S_IFBLK | 0600, makedev(7, (unsigned int)n)) && errno != EEXIST) fail("loop node failed");
	int loop = open(name, O_RDWR | O_CLOEXEC);
	if (loop < 0) fail("loop device node unavailable");
	overlay_fd = loop;
	int source = device(part, writable ? O_RDWR : O_RDONLY, &size);
	if (ioctl(loop, LOOP_SET_FD, source)) fail("loop attach failed");
	struct loop_info64 info = { .lo_offset = found, .lo_sizelimit = size - found,
		.lo_flags = LO_FLAGS_AUTOCLEAR | (writable ? 0 : LO_FLAGS_READ_ONLY) };
	if (ioctl(loop, LOOP_SET_STATUS64, &info)) fail("loop offset failed");
	close(source);
	return loop;
}
static void loop_name(int fd, char name[64])
{
	struct stat st;
	if (fstat(fd, &st)) fail("loop stat failed");
	snprintf(name, 64, "loop%u", minor(st.st_rdev));
}
static uint64_t prefix_offset(int loop)
{
	struct loop_info64 info;
	if (ioctl(loop, LOOP_GET_STATUS64, &info)) fail("loop geometry unavailable");
	return info.lo_offset;
}
static bool existing_kit(void)
{
	const char *paths[] = { "upper/etc/init.d/air6-openwrt", "upper/etc/rc.d/S00-air6-openwrt",
		"upper/usr/libexec/air6-autoboot", "upper/usr/libexec/air6-boot" };
	for (size_t i = 0; i < sizeof(paths) / sizeof(paths[0]); i++) {
		char path[1024]; struct stat st;
		snprintf(path, sizeof(path), "%s/%s", view, paths[i]);
		if (!lstat(path, &st)) return true;
		if (errno != ENOENT) fail("overlay lookup failed");
	}
	return false;
}
#define BOOT_DIR "usr/libexec/air6-boot/"
#define INIT_LINK "etc/rc.d/S00-air6-openwrt"
#define INIT_TARGET "../init.d/air6-openwrt"

static bool hook_matches(const char *root)
{
	char path[1024], target[sizeof(INIT_TARGET)];
	snprintf(path, sizeof(path), "%s/" INIT_LINK, root);
	ssize_t n = readlink(path, target, sizeof(target));
	return n == (ssize_t)sizeof(INIT_TARGET) - 1 && !memcmp(target, INIT_TARGET, sizeof(INIT_TARGET) - 1);
}
static bool kit_digest(const char *root, const char *name, bool executable, char hash[65], mode_t *mode)
{
	char path[1024];
	struct stat st;
	if (snprintf(path, sizeof(path), "%s/%s", root, name) >= (int)sizeof(path) ||
	    lstat(path, &st) || !S_ISREG(st.st_mode) || st.st_uid || st.st_gid || st.st_nlink != 1 ||
	    st.st_size <= 0 || st.st_size > 2 * CHUNK || (st.st_mode & 07022) ||
	    !(st.st_mode & S_IRUSR) || (executable && !(st.st_mode & S_IXUSR))) return false;
	int fd = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
	if (fd < 0) return false;
	*mode = st.st_mode & 0777;
	extent_hash(fd, 0, (uint64_t)st.st_size, hash);
	close(fd);
	return true;
}
static bool same_file(const char *root, const char *name, bool executable)
{
	char expected[65], actual[65];
	mode_t want, got;
	if (!kit_digest("kit", name, executable, expected, &want)) return false;
	if (!strcmp(root, "kit")) return true;
	return kit_digest(root, name, executable, actual, &got) && want == got && !strcmp(expected, actual);
}
static bool loader_dirs(const char *root)
{
	const char *dirs[] = {"", "/etc", "/etc/rc.d", "/etc/init.d", "/usr", "/usr/libexec", "/usr/libexec/air6-boot"};
	for (size_t i = 0; i < sizeof(dirs) / sizeof(dirs[0]); i++) {
		char path[1024]; struct stat st;
		snprintf(path, sizeof(path), "%s%s", root, dirs[i]);
		if (lstat(path, &st) || !S_ISDIR(st.st_mode) || st.st_uid || st.st_gid || (st.st_mode & 0022)) return false;
	}
	return true;
}

/* Refuse links, nested directories and unexpected metadata before copying
 * anything. The host also checks the complete canonical kit against a release. */
static int runtime_count(const char *path)
{
	struct stat st;
	if (lstat(path, &st) || !S_ISDIR(st.st_mode) || st.st_uid || st.st_gid ||
	    (st.st_mode & 07777) != 0755) return -1;
	DIR *dir = opendir(path);
	if (!dir) return -1;
	int count = 0;
	off_t bytes = 0;
	for (;;) {
		errno = 0;
		struct dirent *entry = readdir(dir);
		if (!entry) { if (errno) count = -1; break; }
		const char *name = entry->d_name;
		if (!strcmp(name, ".") || !strcmp(name, "..")) continue;
		if (fstatat(dirfd(dir), name, &st, AT_SYMLINK_NOFOLLOW) || !S_ISREG(st.st_mode) ||
		    st.st_uid || st.st_gid || st.st_nlink != 1 || st.st_size <= 0 ||
		    st.st_size > 2 * CHUNK || (bytes += st.st_size) > 2 * CHUNK ||
		    ((st.st_mode & 07777) != 0755 && (st.st_mode & 07777) != 0644) || ++count > 32) {
			count = -1;
			break;
		}
	}
	closedir(dir);
	return count;
}

static bool staged_runtime(const char *path)
{
	int count = runtime_count("kit/" BOOT_DIR);
	if (count <= 0 || count != runtime_count(path)) return false;
	DIR *dir = opendir("kit/" BOOT_DIR);
	if (!dir) return false;
	struct dirent *entry;
	while ((entry = readdir(dir))) {
		const char *name = entry->d_name;
		if (!strcmp(name, ".") || !strcmp(name, "..")) continue;
		char want[65], got[65];
		mode_t a, b;
		if (!kit_digest("kit/" BOOT_DIR, name, false, want, &a) ||
		    !kit_digest(path, name, false, got, &b) || a != b || strcmp(want, got)) break;
		count--;
	}
	closedir(dir);
	return count == 0;
}

static bool same_loader(const char *root, bool active)
{
	char runtime[1024];
	snprintf(runtime, sizeof(runtime), "%s/" BOOT_DIR, root);
	if (!loader_dirs(root) || (active && !hook_matches(root)) ||
	    !same_file(root, "etc/init.d/air6-openwrt", true) ||
	    !same_file(root, "usr/libexec/air6-autoboot", true) ||
	    !same_file(root, BOOT_DIR "air6-stock-s00", true)) return false;
	return !strcmp(root, "kit") ? runtime_count(runtime) > 0 : staged_runtime(runtime);
}
/* Report metadata only. A complete kit comparison is reserved for maintenance. */
static const char *loader_version(const char *root, char version[13])
{
	char path[1024], data[13];
	struct stat st;
	if (!loader_dirs(root) || !hook_matches(root)) return "unreadable";
	snprintf(path, sizeof(path), "%s/" BOOT_DIR "VERSION", root);
	if (lstat(path, &st)) return errno == ENOENT ? "unversioned" : "unreadable";
	if (!S_ISREG(st.st_mode) || st.st_nlink != 1 || st.st_uid || st.st_gid ||
	    (st.st_mode & 07777) != 0644) return "unreadable";
	if (st.st_size < 6 || st.st_size >= (off_t)sizeof(data)) return "invalid";
	int fd = open(path, O_RDONLY | O_NONBLOCK | O_NOFOLLOW | O_CLOEXEC);
	if (fd < 0) return "unreadable";
	ssize_t n = read(fd, data, sizeof(data));
	close(fd);
	if (n != st.st_size) return "unreadable";
	if (data[n - 1] != '\n' || memchr(data, 0, n)) return "invalid";
	data[n - 1] = 0;
	regex_t pattern;
	if (regcomp(&pattern, "^(0|[1-9][0-9]{0,2})([.](0|[1-9][0-9]{0,2})){2}$", REG_EXTENDED | REG_NOSUB))
		return "unreadable";
	int invalid = regexec(&pattern, data, 0, NULL, 0);
	regfree(&pattern);
	if (invalid) return "invalid";
	memcpy(version, data, n);
	return "available";
}

enum overlay_op { OVERLAY_PROBE, OVERLAY_VERIFY, OVERLAY_INSTALL };
static void overlay(enum overlay_op op, char answer[1024])
{
	bool install = op == OVERLAY_INSTALL;
	if (install && !authorized) fail("overlay write is not authorized");
	if (op != OVERLAY_PROBE && !hook_matches("kit")) fail("invalid staged loader hook");
	char root[640];
	snprintf(root, sizeof(root), "%s/upper", view);
	int loop = overlay_loop(39, install); char name[64]; loop_name(loop, name);
	uint64_t prefix = prefix_offset(loop), size; int disk = device(39, O_RDONLY, &size);
	char before[65] = "", after[65];
	if (install) extent_hash(disk, 0, prefix, before);
	if (mount(name, view, "ext4", MS_RDONLY | MS_NODEV | MS_NOSUID | MS_NOEXEC, "noload")) fail("overlay probe mount failed");
	view_mounted = true;
	bool exists = existing_kit();
	char version[13] = "";
	const char *status = "not_installed";
	if (op == OVERLAY_PROBE && exists) status = loader_version(root, version);
	if (op == OVERLAY_VERIFY && (!exists || !same_loader(root, true)))
		fail("installed loader missing or differs from this kit; reflash cannot update the loader");
	if (umount(view)) fail("overlay probe unmount failed");
	view_mounted = false;
	if (install && exists) fail("existing kit; run device-rollback first");
	if (install) {
		char *check[] = { "./e2fsck", "-fp", name, NULL };
		if (run(check) > 1) fail("overlay check failed");
		if (mount(name, view, "ext4", MS_NODEV | MS_NOSUID | MS_NOEXEC, "")) fail("overlay mount failed");
		view_mounted = true;
		if (existing_kit()) fail("existing loader after overlay repair; rollback required");
		bool failed = false;
		const char *parents[] = { "upper", "work", "upper/etc", "upper/etc/init.d", "upper/etc/rc.d", "upper/usr", "upper/usr/libexec" };
		for (size_t i = 0; i < sizeof(parents) / sizeof(parents[0]); i++) {
			char path[1024]; struct stat st; snprintf(path, sizeof(path), "%s/%s", view, parents[i]);
			if (lstat(path, &st)) {
				if (i < 2 || errno != ENOENT || mkdir(path, 0755) || lstat(path, &st)) { failed = true; break; }
			}
			if (!S_ISDIR(st.st_mode) || chmod(path, 0755)) { failed = true; break; }
		}
		char tools[1024], init[1024], hook[1024];
		snprintf(tools, sizeof(tools), "%s/usr/libexec", root);
		snprintf(init, sizeof(init), "%s/etc/init.d", root);
		snprintf(hook, sizeof(hook), "%s/" INIT_LINK, root);
		char *copy_tools[] = { "/bin/cp", "-a", "./kit/usr/libexec/air6-boot",
			"./kit/usr/libexec/air6-autoboot", tools, NULL };
		char *copy_init[] = { "/bin/cp", "-a", "./kit/etc/init.d/air6-openwrt", init, NULL };
		/* Publish the hook only after the files it launches are complete and durable. */
		int fd = open(view, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
		if (failed || fd < 0 || run(copy_tools) || run(copy_init) || syncfs(fd) ||
		    !same_loader(root, false) || symlink(INIT_TARGET, hook) || syncfs(fd))
			fail("overlay install failed; rollback required");
		close(fd);
		if (umount(view)) fail("overlay unmount failed");
		view_mounted = false;
		check[1] = "-fn";
		if (run(check)) fail("overlay read-only check failed");
		if (mount(name, view, "ext4", MS_RDONLY | MS_NODEV | MS_NOSUID | MS_NOEXEC, "noload"))
			fail("installed loader readback mount failed");
		view_mounted = true;
		if (!same_loader(root, true)) fail("installed loader readback failed; rollback required");
		if (umount(view)) fail("installed loader readback unmount failed");
		view_mounted = false;
	}
	if (install) {
		extent_hash(disk, 0, prefix, after);
		if (strcmp(before, after)) fail("SquashFS prefix changed");
	}
	close(disk); close(loop); overlay_fd = -1;
	char metadata[128] = "";
	if (op == OVERLAY_PROBE)
		snprintf(metadata, sizeof(metadata), ",\"loader_version_status\":\"%s\",\"loader_version\":%s%s%s",
			 status, *version ? "\"" : "", *version ? version : "null", *version ? "\"" : "");
	snprintf(answer, 1024, "{\"installed\":%s,\"prefix_bytes\":%" PRIu64 ",\"prefix_sha256\":\"%s\"%s}",
		 exists || install ? "true" : "false", prefix, before, metadata);
}
static int kernel_target(int flags, uint64_t *size)
{
 uint64_t start,sectors,other_start,other_sectors;char label[73],value[64];
 int fd=device(44,flags,size);
 if(!gpt_entry(44,&start,&sectors,label) || strcmp(label,"openwrt_kernel") ||
    sectors<8 || sectors%8 || sectors>UINT64_MAX/512 || *size!=sectors*512)
  fail("unsupported kernel identity or capacity");
 text_file("/sys/class/block/mmcblk0p44/start",value,sizeof(value));
 value[strcspn(value,"\n")]=0;
 if(number(value)!=start) fail("kernel GPT and active partition start differ");
 if(!gpt_entry(43,&other_start,&other_sectors,label) || strcmp(label,"user_data") ||
    other_start+other_sectors!=start) fail("kernel must follow the installed user_data extent");
 if(!gpt_entry(45,&other_start,&other_sectors,label) || strcmp(label,"openwrt_rootfs") ||
    start+sectors!=other_start) fail("kernel must precede the installed rootfs extent");
 uint64_t root_size;int root_fd=device(45,O_RDONLY,&root_size);close(root_fd);
 if(other_sectors>UINT64_MAX/512 || root_size!=other_sectors*512) fail("rootfs capacity differs from current GPT");
 text_file("/sys/class/block/mmcblk0p45/start",value,sizeof(value));value[strcspn(value,"\n")]=0;
 if(number(value)!=other_start) fail("rootfs GPT and active partition start differ");
 for(unsigned n=1;n<=128;n++) {
  if(n==44 || !gpt_entry(n,&other_start,&other_sectors,label)) continue;
  if(!strcmp(label,"openwrt_kernel") || (n!=45 && !strcmp(label,"openwrt_rootfs")))
   fail("OpenWrt target labels must be unique");
  if(start<other_start+other_sectors && other_start<start+sectors)
   fail("kernel extent overlaps another current partition");
 }
 return fd;
}

static void invalidate_kernel(void)
{
 if(!authorized) fail("kernel invalidation is not authorized");
 uint64_t size;
 int fd=kernel_target(O_RDWR,&size);
 struct stat st;
 if(stat("kernel.fit",&st) || st.st_size<40 || (uint64_t)st.st_size>size)
  fail("FIT exceeds kernel capacity before invalidation");
 check_fit("kernel.fit",size);
 unsigned char zero[4096]={0},actual[4096];
 if(pwrite(fd,zero,sizeof(zero),0)!=sizeof(zero) || fsync(fd) ||
    pread(fd,actual,sizeof(actual),0)!=sizeof(actual) || memcmp(zero,actual,sizeof(zero)))
  fail("kernel header invalidation readback failed");
 close(fd);kernel_invalidated=true;
}

static void verify_payload(void)
{
 uint64_t size;
 int fd=kernel_target(O_RDONLY,&size);
 struct stat st;
 if(stat("kernel.fit",&st) || !S_ISREG(st.st_mode) || st.st_size<40 || (uint64_t)st.st_size>size)
  fail("staged FIT does not fit kernel region");
 check_fit("kernel.fit",size);
 int source=open("kernel.fit",O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
 if(source<0) fail("staged FIT open failed");
 char expected[65],actual[65];
 extent_hash(source,0,(uint64_t)st.st_size,expected);
 extent_hash(fd,0,(uint64_t)st.st_size,actual);
 close(source);close(fd);
 if(strcmp(expected,actual)) fail("FIT readback digest differs");
}
static void restore_overlay(const char *offset_text, const char *length_text, const char *prefix_hash,
			    const char *expected, const char *resource, char answer[1024])
{
	uint64_t offset = number(offset_text), length = number(length_text), size;
	int fd = device(39, O_RDONLY, &size); unsigned char super[96]; uint64_t used;
	if (pread(fd, super, sizeof(super), 0) != sizeof(super) || memcmp(super, "hsqs", 4)) fail("p39 prefix is not SquashFS");
	memcpy(&used, super + 40, sizeof(used));
	if (used < 96 || used > offset || offset >= size || offset % 65536 || length != size - offset)
		fail("invalid p39 overlay restore extent");
	char before[65], after[65]; extent_hash(fd, 0, offset, before);
	if (strcmp(before, prefix_hash)) fail("p39 prefix differs before restore");
	write_device(39, offset, length, resource, expected, answer, true);
	extent_hash(fd, 0, offset, after); close(fd);
	if (strcmp(before, after)) fail("p39 prefix changed during restore");
}
static void boot_slot(const char *slot, const char *before_hash, char answer[1024])
{
	if (!authorized || strlen(slot) != 1 || (slot[0] != 'a' && slot[0] != 'b')) fail("invalid slot request");
	uint64_t size; int fd = device(1, O_RDONLY, &size);
	unsigned char before[512], after[512], readback[512];
	if (size < 2560 || pread(fd, before, sizeof(before), 2048) != sizeof(before)) fail("misc read failed");
	char digest[65]; struct hash h = hash_initial(); hash_update(&h, before, sizeof(before)); hex_digest(&h, digest);
	if (strcmp(digest, before_hash) || memcmp(before + 4, "BCAB", 4) || memcmp(before + 8, "\1\2\0\0", 4) ||
	    !((before[12] == 14 && before[17] == 15) || (before[12] == 15 && before[17] == 14)) ||
	    before[13] > 3 || before[18] > 3 || before[14] != 1 || before[19] != 1 ||
	    memcmp(before, "\0\0\0\0", 4) || before[15] || before[16])
		fail("unsupported BCAB record or preimage differs");
	unsigned int target = slot[0] == 'a' ? 12 : 17, other = slot[0] == 'a' ? 17 : 12;
	memcpy(after, before, sizeof(after));
	after[target] = 15; after[other] = 14; after[target + 1] = 0;
	if (before[other + 2] == 1) after[other + 1] = 0;
	bool changed = memcmp(before, after, sizeof(before)) != 0;
	close(fd);
	if (changed) {
		fd = device(1, O_RDWR, &size);
		if (pread(fd, readback, sizeof(readback), 2048) != sizeof(readback) || memcmp(readback, before, sizeof(before)))
			fail("misc changed before write");
		if (pwrite(fd, after, sizeof(after), 2048) != sizeof(after) || fsync(fd) ||
		    pread(fd, readback, sizeof(readback), 2048) != sizeof(readback) || memcmp(after, readback, sizeof(after)))
			fail("misc write or readback failed");
		close(fd);
	}
	h = hash_initial(); hash_update(&h, after, sizeof(after)); hex_digest(&h, digest);
	snprintf(answer, 1024, "{\"changed\":%s,\"slot\":\"%s\",\"sector_sha256\":\"%s\"}", changed ? "true" : "false", slot, digest);
}
/* Read-only filesystem sizing; resize2fs -P does not modify the volume. */
static void usage43(char answer[1024])
{
	char partition[640]; partition_path(43, partition);
	uint64_t size; int fd = device(43, O_RDONLY, &size);
	unsigned char super[1024];
	if (pread(fd, super, sizeof(super), 1024) != sizeof(super)) fail("p43 superblock unavailable");
	close(fd);
	uint32_t blocks, free_blocks, shift, high;
	memcpy(&blocks, super + 4, 4); memcpy(&free_blocks, super + 12, 4);
	memcpy(&shift, super + 24, 4); memcpy(&high, super + 0x150, 4);
	if (super[56] != 0x53 || super[57] != 0xef || shift > 6 || high || !blocks ||
	    free_blocks > blocks || ((uint64_t)blocks << (10 + shift)) > size) fail("unsupported p43 ext4 geometry");
	int pipes[2]; if (pipe(pipes)) fail("size probe pipe failed");
	pid_t pid = fork(); if (pid < 0) fail("size probe fork failed");
	if (!pid) {
		close(pipes[0]);
		if (dup2(pipes[1], 1) < 0 || dup2(pipes[1], 2) < 0) _exit(127);
		close(pipes[1]); execl("./resize2fs", "resize2fs", "-f", "-P", partition, (char *)NULL); _exit(127);
	}
	close(pipes[1]); char output[4096]; size_t used = 0; ssize_t n;
	while ((n = read(pipes[0], output + used, sizeof(output) - 1 - used)) > 0) {
		used += (size_t)n; if (used == sizeof(output) - 1) fail("size probe output too long");
	}
	close(pipes[0]); output[used] = 0; int status;
	while (waitpid(pid, &status, 0) < 0) if (errno != EINTR) fail("size probe wait failed");
	char *estimate = strstr(output, "Estimated minimum size of the filesystem: ");
	unsigned long long minimum = 0;
	if (n < 0 || !WIFEXITED(status) || WEXITSTATUS(status) || !estimate ||
	    sscanf(estimate, "Estimated minimum size of the filesystem: %llu", &minimum) != 1 ||
	    !minimum || minimum > blocks) {
		minimum = (unsigned long long)(blocks - free_blocks) + (32ULL * 1024ULL * 1024ULL >> (10 + shift));
		if (minimum > blocks) minimum = blocks;
	}
	snprintf(answer, 1024, "{\"filesystem_bytes\":%" PRIu64 ",\"used_bytes\":%" PRIu64
		",\"estimated_minimum_bytes\":%" PRIu64 ",\"block_bytes\":%u,\"minimum_is_estimate\":true}",
		(uint64_t)blocks << (10 + shift), (uint64_t)(blocks - free_blocks) << (10 + shift),
		(uint64_t)minimum << (10 + shift), 1024U << shift);
}
static void format_data(char answer[1024])
{
	if (!authorized) fail("data format is not authorized");
	uint64_t start[4], sectors[4]; char label[73];
	const char *labels[] = {"user_data", "openwrt_kernel", "openwrt_rootfs", "openwrt_data"};
	for (unsigned int i = 0; i < 4; i++) {
		if (!gpt_entry(43 + i, &start[i], &sectors[i], label) || strcmp(label, labels[i]) ||
		    sectors[i] % 8 || (i && start[i - 1] + sectors[i - 1] != start[i])) fail("format requires contiguous p43..p46");
	}
	if (sectors[1] < 8 || sectors[2] < 262144 || sectors[3] < 32768) fail("invalid data format geometry");
	char partition[640]; partition_path(46, partition);
	uint64_t size; int fd = device(46, O_RDONLY, &size);
	if (size != sectors[3] * 512) fail("p46 public size differs");
	close(fd);
	/* Explicit profile: no dependency on the stock /etc/mke2fs.conf. */
	if (setenv("MKE2FS_CONFIG", "/nonexistent-air6-mke2fs.conf", 1)) fail("format environment failed");
	char *mkfs[] = {"./mke2fs", "-q", "-t", "ext4", "-F", "-b", "4096", "-I", "256",
		"-O", "has_journal,extent,huge_file,flex_bg,metadata_csum,64bit,dir_nlink,extra_isize",
		"-E", "lazy_itable_init=0,lazy_journal_init=0", "-L", "openwrt_data", partition, NULL};
	if (run(mkfs)) fail("p46 ext4 format failed");
	char *check[] = {"./e2fsck", "-fn", partition, NULL};
	if (run(check)) fail("p46 read-only filesystem check failed");
	fd = device(46, O_RDONLY, &size); unsigned char super[1024];
	if (pread(fd, super, sizeof(super), 1024) != sizeof(super) || super[56] != 0x53 || super[57] != 0xef ||
	    memcmp(super + 120, "openwrt_data\0\0\0\0\0", 16)) fail("p46 ext4 label readback differs");
	close(fd);
	snprintf(answer, 1024, "{\"partition\":46,\"filesystem\":\"ext4\",\"label\":\"openwrt_data\",\"e2fsck\":\"clean\"}");
}
static unsigned int fota_part(const char *slot)
{
	if (!strcmp(slot, "a")) return 26;
	if (!strcmp(slot, "b")) return 39;
	fail("invalid FOTA slot"); return 0;
}
static void tree_hash(const char *path, const char *relative, struct hash *hash, unsigned int depth, const char *exclude)
{
	if (depth > 64) fail("overlay directory nesting too deep");
	struct dirent **entries; int count = scandir(path, &entries, NULL, alphasort);
	if (count < 0) fail("overlay tree enumeration failed");
	for (int i = 0; i < count; i++) {
		const char *name = entries[i]->d_name;
		if (!strcmp(name, ".") || !strcmp(name, "..")) { free(entries[i]); continue; }
		char child[2048], rel[2048]; struct stat st;
		if (snprintf(child, sizeof(child), "%s/%s", path, name) >= (int)sizeof(child) ||
		    snprintf(rel, sizeof(rel), "%s/%s", relative, name) >= (int)sizeof(rel) || lstat(child, &st)) fail("overlay tree stat failed");
		if (!strcmp(rel, exclude)) { free(entries[i]); continue; }
		hash_update(hash, rel, strlen(rel) + 1);
		hash_update(hash, &st.st_mode, sizeof(st.st_mode));
		hash_update(hash, &st.st_uid, sizeof(st.st_uid)); hash_update(hash, &st.st_gid, sizeof(st.st_gid));
		if (S_ISDIR(st.st_mode)) tree_hash(child, rel, hash, depth + 1, exclude);
		else if (S_ISREG(st.st_mode)) {
			int fd = open(child, O_RDONLY | O_NOFOLLOW | O_CLOEXEC); char digest[65];
			if (fd < 0) fail("overlay file read failed");
			extent_hash(fd, 0, (uint64_t)st.st_size, digest); close(fd); hash_update(hash, digest, 65);
		} else if (S_ISLNK(st.st_mode)) {
			char target[2048]; ssize_t n = readlink(child, target, sizeof(target) - 1);
			if (n < 0 || (size_t)n == sizeof(target) - 1) fail("overlay symlink read failed");
			target[n] = 0; hash_update(hash, target, (size_t)n + 1);
		} else { hash_update(hash, &st.st_rdev, sizeof(st.st_rdev)); }
		free(entries[i]);
	}
	free(entries);
}
static int fota_file(bool writable)
{
	int fd = open(view, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
	const char *dirs[] = {"upper", "etc", "config"};
	for (size_t i = 0; i < 3; i++) {
		int next = fd < 0 ? -1 : openat(fd, dirs[i], O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
		if (fd >= 0) close(fd);
		if (next < 0) fail("saved FOTA configuration directory unavailable");
		fd = next;
	}
	int file = openat(fd, "fota", (writable ? O_RDWR : O_RDONLY) | O_NOFOLLOW | O_CLOEXEC);
	close(fd); struct stat st;
	if (file < 0 || fstat(file, &st) || !S_ISREG(st.st_mode) || st.st_nlink != 1 || st.st_size < 1 || st.st_size > 65536)
		fail("saved FOTA configuration unavailable or unsafe");
	return file;
}
static void mount_view(int loop, bool writable)
{
	char name[64]; loop_name(loop, name);
	if (mount(name, view, "ext4", MS_NODEV | MS_NOSUID | MS_NOEXEC | MS_NOATIME | (writable ? 0 : MS_RDONLY),
		writable ? "" : "noload")) fail("overlay mount failed");
	view_mounted = true;
}
static void clean_view(void)
{
	if (umount(view)) fail("overlay clean unmount failed");
	view_mounted = false;
}
static void tree_digest(const char *path, const char *exclude, char digest[65])
{
	struct hash tree = hash_initial();
	tree_hash(path, "", &tree, 0, exclude);
	hex_digest(&tree, digest);
}

/* Optional evidence for the four stock MCF volumes. Do not replay journals
 * or require a mountable filesystem to capture a raw backup. */
static void mcf_digest(unsigned int part, char answer[1024])
{
	if (part < 7 || part > 10) fail("invalid MCF partition");
	strcpy(answer, "-");
	uint64_t size;
	int fd = device(part, O_RDONLY, &size);
	unsigned char sb[1024];
	ssize_t n = pread(fd, sb, sizeof(sb), 1024);
	close(fd);
	if (n != sizeof(sb) || size != 8 * CHUNK || sb[56] != 0x53 || sb[57] != 0xef ||
	    sb[58] != 1 || sb[59] || (sb[96] & 4)) return;
	uint32_t blocks, shift, high;
	memcpy(&blocks, sb + 4, 4); memcpy(&shift, sb + 24, 4); memcpy(&high, sb + 0x150, 4);
	if (shift > 6 || high || ((uint64_t)blocks << (10 + shift)) != size) return;

	char path[640]; partition_path(part, path);
	if (mount(path, view, "ext4", MS_RDONLY | MS_NODEV | MS_NOSUID | MS_NOEXEC | MS_NOATIME, "noload")) return;
	view_mounted = true;
	struct stat st;
	if (stat(view, &st)) fail("MCF root stat failed");
	struct hash tree = hash_initial();
	hash_update(&tree, &shift, sizeof(shift));
	hash_update(&tree, sb + 92, 28); /* feature flags and filesystem UUID */
	hash_update(&tree, &st.st_mode, sizeof(st.st_mode));
	hash_update(&tree, &st.st_uid, sizeof(st.st_uid));
	hash_update(&tree, &st.st_gid, sizeof(st.st_gid));
	tree_hash(view, "", &tree, 0, "");
	clean_view();
	hex_digest(&tree, answer);
}

#define ACTIVE "/upper/usr/libexec/air6-boot"
#define TEMPORARY "/upper/usr/libexec/.air6-update"

static void loader_snapshot(char hash[65])
{
	char root[640], active[700], link[700], temporary[700];
	struct stat st;
	snprintf(root, sizeof(root), "%s/upper", view);
	snprintf(active, sizeof(active), "%s" ACTIVE, view);
	snprintf(temporary, sizeof(temporary), "%s" TEMPORARY, view);
	snprintf(link, sizeof(link), "%s/" INIT_LINK, root);
	if (!loader_dirs(root) || !hook_matches(root) || lstat(link, &st) || st.st_uid || st.st_gid ||
	    !same_file(root, "etc/init.d/air6-openwrt", true) ||
	    !same_file(root, "usr/libexec/air6-autoboot", true) ||
	    runtime_count(active) <= 0 || !lstat(temporary, &st) || errno != ENOENT)
		fail("unsafe loader, changed launcher or unfinished update");
	tree_digest(active, "", hash);
}

static char exported[65];

static void export_loader(const char *id)
{
	int loop = overlay_loop(39, false);
	mount_view(loop, false);
	loader_snapshot(exported);
	char root[640], tar[640];
	snprintf(root, sizeof(root), "%s/upper", view);
	snprintf(tar, sizeof(tar), "%s/current.tar", directory);
	char *pack[] = {"/bin/tar", "-cf", tar, "-C", root, "etc/init.d/air6-openwrt",
		INIT_LINK, "usr/libexec/air6-autoboot", BOOT_DIR, NULL};
	if (run(pack)) fail("cannot export installed loader");
	clean_view();
	close(loop);
	overlay_fd = -1;
	int fd = open("current.tar", O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
	struct stat st;
	if (fd < 0 || fstat(fd, &st) || st.st_size <= 0 || st.st_size > 2 * CHUNK)
		fail("invalid loader export");
	result(id, "ok", fd, 0, (uint64_t)st.st_size, NULL);
	close(fd);
}

/* Both trees are flat. Never recursively remove a directory from the device. */
static bool remove_runtime(const char *path)
{
	int fd = open(path, O_DIRECTORY | O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
	if (fd < 0) return errno == ENOENT;
	DIR *dir = fdopendir(fd);
	if (!dir) { close(fd); return false; }
	struct dirent *entry;
	while ((entry = readdir(dir))) {
		const char *name = entry->d_name;
		if (!strcmp(name, ".") || !strcmp(name, "..")) continue;
		if (unlinkat(fd, name, 0)) break;
	}
	closedir(dir);
	return !rmdir(path);
}

static void update_loader(char answer[1024])
{
	if (!authorized || !*exported) fail("export loader before updating");
	int loop = overlay_loop(39, true);
	uint64_t prefix = prefix_offset(loop), size;
	int disk = device(39, O_RDONLY, &size);
	char name[64], before[65], others[65], actual[65], active[700], temp[700], root[640];
	loop_name(loop, name);
	snprintf(root, sizeof(root), "%s/upper", view);
	snprintf(active, sizeof(active), "%s" ACTIVE, view);
	snprintf(temp, sizeof(temp), "%s" TEMPORARY, view);
	char *check[] = {"./e2fsck", "-fn", name, NULL};
	if (run(check)) fail("loader update requires a clean overlay");
	extent_hash(disk, 0, prefix, before);
	mount_view(loop, false);
	tree_digest(view, ACTIVE, others);
	clean_view();
	mount_view(loop, true);
	loader_snapshot(actual);
	if (strcmp(actual, exported)) fail("loader changed since export");
	int fd = open(view, O_DIRECTORY | O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
	char *copy[] = {"/bin/cp", "-a", "kit/usr/libexec/air6-boot", temp, NULL};
	if (fd < 0) fail("cannot open loader filesystem");
	/* One ext4 exchange keeps the launcher pointed at a complete directory.
	 * Never fall back to replacing live binaries one at a time. */
	if (run(copy) || syncfs(fd) || !staged_runtime(temp) ||
	    syscall(SYS_renameat2, AT_FDCWD, active, AT_FDCWD, temp, RENAME_EXCHANGE)) {
		if (!remove_runtime(temp) || syncfs(fd)) fail("loader staging cleanup failed");
		fail("loader staging or exchange failed; original retained");
	}
	if (syncfs(fd) || !same_loader(root, true)) fail("loader exchanged; check both directories");
	tree_digest(temp, "", actual);
	if (strcmp(actual, exported) || !remove_runtime(temp) || syncfs(fd)) fail("loader exchanged; check old files");
	close(fd);
	clean_view();
	if (run(check)) fail("loader filesystem readback failed");
	mount_view(loop, false);
	if (!same_loader(root, true)) fail("loader readback failed");
	tree_digest(view, ACTIVE, actual);
	if (strcmp(actual, others)) fail("unrelated overlay files changed");
	clean_view();
	extent_hash(disk, 0, prefix, actual);
	close(disk);
	close(loop);
	overlay_fd = -1;
	if (strcmp(before, actual)) fail("loader update changed prefix");
	strcpy(answer, "verified");
}

static size_t read_config(int file, unsigned char content[65536], char digest[65])
{
	struct stat st;
	if (fstat(file, &st) || st.st_size <= 0 || st.st_size > 65536 ||
	    pread(file, content, st.st_size, 0) != st.st_size) fail("FOTA read failed");
	struct hash hash = hash_initial();
	hash_update(&hash, content, st.st_size);
	hex_digest(&hash, digest);
	return (size_t)st.st_size;
}

/* Independently restrict the C writer to the named UCI boolean as well. */
static size_t fota_boolean_offset(const unsigned char *content, size_t length)
{
	if (memchr(content, 0, length)) fail("FOTA file contains NUL");
	char *copy = malloc(length + 1); if (!copy) fail("FOTA parser allocation failed");
	memcpy(copy, content, length); copy[length] = 0;
	regex_t header, named, option;
	if (regcomp(&header, "^[ \t]*config[ \t]", REG_EXTENDED) ||
	    regcomp(&named, "^[ \t]*config[ \t]+[^ \t]+[ \t]+(config|'config'|\"config\")[ \t]*(#.*)?\r?$", REG_EXTENDED) ||
	    regcomp(&option, "^[ \t]*option[ \t]+(enabled|'enabled'|\"enabled\")[ \t]+([01]|'[01]'|\"[01]\")[ \t]*(#.*)?\r?$", REG_EXTENDED))
		fail("FOTA parser initialization failed");
	bool active = false; unsigned int sections = 0, options = 0; size_t at = 0;
	for (char *line = copy; line;) {
		char *next = strchr(line, '\n'); if (next) *next++ = 0;
		if (!regexec(&header, line, 0, NULL, 0)) {
			active = !regexec(&named, line, 0, NULL, 0); sections += active;
		} else if (active) {
			regmatch_t matches[4];
			if (!regexec(&option, line, 4, matches, 0)) {
				at = (size_t)(line - copy) + (size_t)matches[2].rm_so;
				if (content[at] == '\'' || content[at] == '"') at++;
				options++;
			}
		}
		line = next;
	}
	regfree(&header); regfree(&named); regfree(&option); free(copy);
	if (sections != 1 || options != 1) fail("ambiguous saved FOTA boolean");
	return at;
}

static void fota(const char *id, const char *op, char **fields, char answer[1024])
{
	unsigned int part = fota_part(fields[2]); bool edit = !strcmp(op, "fota-edit");
	if (edit && !authorized) fail("FOTA write is not authorized");
	uint64_t start, sectors; char label[73];
	if (!gpt_entry(part, &start, &sectors, label) || strcmp(label, part == 26 ? "rootfs_a" : "rootfs_b")) fail("FOTA partition identity differs");
	int loop = overlay_loop(part, edit); uint64_t prefix = prefix_offset(loop), size;
	mount_view(loop, false);
	int file = fota_file(false);
	unsigned char content[65536];
	char config[65], others[65], prefix_hash[65] = "";
	size_t length = read_config(file, content, config);
	close(file);
	if (!strcmp(op, "fota-read")) {
		result(id, "ok", -1, 0, length, (const char *)content);
	} else {
		tree_digest(view, "/upper/etc/config/fota", others);
		if (edit) {
			uint64_t at = number(fields[3]);
			const char *value = fields[5];
			if (strcmp(config, fields[4]) || at >= length || at != fota_boolean_offset(content, length) ||
			    strlen(value) != 1 || (*value != '0' && *value != '1') || content[at] == *value)
				fail("FOTA preimage differs");
			int disk = device(part, O_RDONLY, &size);
			extent_hash(disk, 0, prefix, prefix_hash);
			if ((strcmp(fields[6], "-") && strcmp(fields[6], prefix_hash)) ||
			    (strcmp(fields[7], "-") && strcmp(fields[7], others)))
				fail("FOTA backup preimage differs");
			clean_view();
			mount_view(loop, true);
			file = fota_file(true);
			char current[65];
			if (read_config(file, content, current) != length || strcmp(current, config))
				fail("FOTA changed before edit");
			content[at] = *value;
			struct hash expected = hash_initial();
			hash_update(&expected, content, length);
			hex_digest(&expected, config);
			if (pwrite(file, value, 1, (off_t)at) != 1 || fsync(file) || syncfs(file))
				fail("FOTA write or sync failed");
			close(file);
			clean_view();
			mount_view(loop, false);
			file = fota_file(false);
			if (read_config(file, content, current) != length || strcmp(config, current))
				fail("FOTA final ro readback failed");
			close(file);
			tree_digest(view, "/upper/etc/config/fota", current);
			if (strcmp(others, current)) fail("FOTA changed unrelated files");
			extent_hash(disk, 0, prefix, current);
			close(disk);
			if (strcmp(prefix_hash, current)) fail("FOTA changed stock prefix");
		}
		snprintf(answer, 1024, "{\"prefix_bytes\":%" PRIu64 ",\"prefix_sha256\":\"%s\","
			 "\"config_sha256\":\"%s\",\"other_files_sha256\":\"%s\"}",
			 prefix, prefix_hash, config, others);
	}
	clean_view();
	if (ioctl(loop, LOOP_CLR_FD, 0)) fail("FOTA loop detach failed");
	close(loop); overlay_fd = -1;
}

int main(int argc, char **argv)
{
	if (argc != 4 || getuid() || strlen(argv[3]) != 32) fail("usage: air6-device-agent PC_IPV4 PORT TOKEN (root early shell only)");
	peer.sin_family = AF_INET; uint64_t port = number(argv[2]);
	if (port < 1024 || port > 65535 || inet_pton(AF_INET, argv[1], &peer.sin_addr) != 1) fail("invalid PC address");
	for (const char *p = argv[3]; *p; p++) if (!strchr("0123456789abcdef", *p)) fail("invalid token");
	peer.sin_port = htons((uint16_t)port); token = argv[3];
	signal(SIGPIPE, SIG_IGN); umask(077);
	if (!getcwd(directory, sizeof(directory)) || strncmp(directory, "/tmp/air6-install.", 18)) fail("run only in a private /tmp/air6-install.* directory");
	struct stat staging;
	if (stat(directory, &staging) || staging.st_uid || (staging.st_mode & 0777) != 0700) fail("staging directory must be root-owned mode 0700");
	snprintf(view, sizeof(view), "%s/view", directory);
	if (mkdir(view, 0700)) fail("staging directory already used");
	int lock = open("/tmp/air6-device-install.lock", O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0600);
	struct stat lock_info;
	if (lock < 0 || fstat(lock, &lock_info) || !S_ISREG(lock_info.st_mode) || lock_info.st_uid ||
	    lock_info.st_nlink != 1 || (lock_info.st_mode & 0777) != 0600 || flock(lock, LOCK_EX | LOCK_NB))
		fail("another installer owns the session or lock is unsafe");
	uint64_t total; int disk = device(0, O_RDONLY, &total);
	int sector;
	if (ioctl(disk, BLKSSZGET, &sector) || sector != 512 || flock(disk, LOCK_EX | LOCK_NB)) fail("disk geometry or lock refused");
	for (;;) {
		uint64_t length; int socket = get("/next", &length);
		char line[2048];
		if (!length || length >= sizeof(line)) fail("invalid command length");
		transfer(socket, line, (size_t)length, false); line[length] = 0; close(socket);
		char *fields[10], *save; size_t count = 0;
		for (char *p = strtok_r(line, " \n", &save); p && count < 10; p = strtok_r(NULL, " \n", &save)) fields[count++] = p;
		if (count < 2) fail("invalid command");
		const char *id = fields[0], *op = fields[1]; char answer[1024] = "ok";
		if (!strcmp(op, "quit") && count == 2) { result(id, "ok", -1, 0, 2, "ok"); break; }
		current_id = id;
		struct stock_identity identity;
		guard(&identity);
		if (!strcmp(op, "info") && count == 2) {
			snprintf(answer, sizeof(answer), "{\"version\":1,\"bytes\":%" PRIu64 ",\"sector\":512,"
				 "\"stock\":\"%s\",\"kernel\":\"%s\",\"slot\":\"%c\",\"early_shell\":true}",
				 total, identity.stock, identity.kernel, identity.slot);
		} else if (!strcmp(op, "part-info") && count == 3) {
			uint64_t size; int fd = device((unsigned int)number(fields[2]), O_RDONLY, &size);
			struct stat st; char path[256], start[64], count_text[64], event[1024];
			if (fstat(fd, &st)) fail("partition identity unavailable");
			close(fd);
			snprintf(path, sizeof(path), "/sys/dev/block/%u:%u/start", major(st.st_rdev), minor(st.st_rdev));
			text_file(path, start, sizeof(start)); start[strcspn(start, "\n")] = 0;
			snprintf(path, sizeof(path), "/sys/dev/block/%u:%u/size", major(st.st_rdev), minor(st.st_rdev));
			text_file(path, count_text, sizeof(count_text)); count_text[strcspn(count_text, "\n")] = 0;
			snprintf(path, sizeof(path), "/sys/dev/block/%u:%u/uevent", major(st.st_rdev), minor(st.st_rdev));
			text_file(path, event, sizeof(event));
			char fallback[73], *label = strstr(event, "\nPARTNAME=");
			if (size != number(count_text) * 512) fail("public partition geometry differs");
			if (label) { label += 10; label[strcspn(label, "\n")] = 0; }
			else {
				uint64_t at, sectors;
				if (!gpt_entry((unsigned int)number(fields[2]), &at, &sectors, fallback) ||
				    at != number(start) || sectors != number(count_text)) fail("GPT and public extents differ");
				label = fallback;
			}
			for (char *p = label; *p; p++) if (!((*p >= 'a' && *p <= 'z') || (*p >= '0' && *p <= '9') || *p == '_')) fail("unsupported partition name");
			snprintf(answer, sizeof(answer), "{\"start\":%" PRIu64 ",\"size\":%" PRIu64 ",\"name\":\"%s\"}", number(start), number(count_text), label);
		} else if (!strcmp(op, "boot-read") && count == 3) {
			int fd = boot_area(fields[2]);
			result(id, "ok", fd, 0, 4 * CHUNK, NULL);
			close(fd);
			current_id = NULL;
			continue;
		} else if (!strcmp(op, "mcf-digest") && count == 3) {
			mcf_digest((unsigned int)number(fields[2]), answer);
		} else if (!strcmp(op, "write-count") && count == 2) {
			snprintf(answer, sizeof(answer), "%" PRIu64, writes("/sys/class/block/mmcblk0/stat"));
		} else if ((!strcmp(op, "read") || !strcmp(op, "hash")) && count == 5) {
			uint64_t size, offset = number(fields[3]), bytes = number(fields[4]);
			int fd = device((unsigned int)number(fields[2]), O_RDONLY, &size);
			if (offset > size || bytes > size - offset || !bytes) fail("read extent outside partition");
			if (!strcmp(op, "read")) { result(id, "ok", fd, offset, bytes, NULL); close(fd); current_id = NULL; continue; }
			extent_hash(fd, offset, bytes, answer); close(fd);
		} else if (!strcmp(op, "authorize") && count == 2) {
			signal(SIGHUP, SIG_IGN);
			signal(SIGINT, SIG_IGN);
			authorized = true;
		} else if (!strcmp(op, "restore-part") && count == 7) {
			restore_part(&identity, fields, answer);
		} else if (!strcmp(op, "stage") && count == 6) {
			if (strcmp(fields[2], "e2fsck") && strcmp(fields[2], "resize2fs") && strcmp(fields[2], "mke2fs") && strcmp(fields[2], "kit.tar") && strcmp(fields[2], "kernel.fit")) fail("invalid staged asset");
			uint64_t size = number(fields[3]); if (size > (!strcmp(fields[2], "kernel.fit") ? 256 : 16) * CHUNK) fail("staged asset too large");
			fetch(fields[5], fields[2], size, fields[4]);
            if (!strcmp(fields[2], "kernel.fit")) check_fit("kernel.fit", size);
			if (!strcmp(fields[2], "kit.tar")) {
				if (mkdir("kit", 0700)) fail("kit already staged");
				char *extract[] = { "/bin/tar", "-xf", "kit.tar", "-C", "kit", NULL };
				if (run(extract)) fail("kit extraction failed");
				if (!same_loader("kit", true)) fail("invalid extracted loader kit");
			}
		} else if ((!strcmp(op, "loader-export") || !strcmp(op, "loader-update")) && count == 2) {
			require_recovery_shell(&identity);
			if (identity.slot == 'a') require_preferred_root(&identity);
			if (!same_loader("kit", true)) fail("requires matching loader kit");
			if (!strcmp(op, "loader-export")) {
				export_loader(id);
				current_id = NULL;
				continue;
			}
			update_loader(answer);
		} else if (!strcmp(op, "invalidate-kernel") && count == 2) {
			require_recovery_shell(&identity);
			if (identity.slot == 'a') require_preferred_root(&identity);
			invalidate_kernel();
        } else if (!strcmp(op, "write") && count == 7) {
			write_device((unsigned int)number(fields[2]), number(fields[3]), number(fields[4]), fields[6], fields[5], answer, false);
		} else if (!strcmp(op, "restore39") && count == 7) {
			restore_overlay(fields[2], fields[3], fields[4], fields[5], fields[6], answer);
		} else if (!strcmp(op, "boot-slot") && count == 4) {
			boot_slot(fields[2], fields[3], answer);
		} else if (!strcmp(op, "reread") && count == 2) {
			refresh_partitions(disk, answer);
		} else if (!strcmp(op, "usage43") && count == 2) {
            usage43(answer);
        } else if (!strcmp(op, "format-data") && count == 2) {
            format_data(answer);
        } else if (((!strcmp(op, "fota-read") || !strcmp(op, "fota-probe")) && count == 3) ||
                   (!strcmp(op, "fota-edit") && count == 8)) {
            fota(id, op, fields, answer);
            if (!strcmp(op, "fota-read")) { current_id = NULL; continue; }
        } else if (!strcmp(op, "shrink") && count == 3) {
			uint64_t sectors = number(fields[2]);
			if (!authorized || sectors < 65536 || sectors % 8) fail("invalid shrink request");
			char partition[640]; partition_path(43, partition);
			char *check[] = { "./e2fsck", "-fn", partition, NULL };
			if (run(check)) fail("p43 read-only precheck failed");
			check[1] = "-fp"; if (run(check) > 1) fail("p43 repair failed");
			char size[64]; snprintf(size, sizeof(size), "%" PRIu64 "K", sectors / 2);
			char *resize[] = { "./resize2fs", "-f", partition, size, NULL };
			if (run(resize)) fail("p43 shrink failed");
			check[1] = "-fn"; if (run(check)) fail("p43 final check failed");
			uint64_t bytes; int fd = device(43, O_RDONLY, &bytes);
			unsigned char super[0x154]; uint32_t blocks, shift, high;
			if (pread(fd, super, sizeof(super), 1024) != sizeof(super)) fail("p43 superblock read failed");
			close(fd); memcpy(&blocks, super + 4, 4); memcpy(&shift, super + 24, 4); memcpy(&high, super + 0x150, 4);
			if (super[56] != 0x53 || super[57] != 0xef || shift > 6 || high ||
			    ((uint64_t)blocks << (10 + shift)) != sectors * 512) fail("p43 resized geometry differs");
		} else if (!strcmp(op, "check43") && count == 2) {
			char partition[640]; partition_path(43, partition);
			char *check[] = { "./e2fsck", "-fn", partition, NULL };
			if (run(check)) fail("restored p43 check failed");
		} else if (!strcmp(op, "overlay-probe") && count == 2) overlay(OVERLAY_PROBE, answer);
		else if (!strcmp(op, "overlay-verify") && count == 2) overlay(OVERLAY_VERIFY, answer);
		else if (!strcmp(op, "overlay-install") && count == 2) overlay(OVERLAY_INSTALL, answer);
		else if (!strcmp(op, "verify-payload") && count == 2) verify_payload();
		else fail("unknown command");
		result(id, "ok", -1, 0, strlen(answer), answer);
		current_id = NULL;
	}
	close(disk); close(lock); rmdir(view);
	return 0;
}
