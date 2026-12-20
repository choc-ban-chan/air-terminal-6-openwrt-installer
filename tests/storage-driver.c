/* SPDX-License-Identifier: GPL-2.0-only */
/* VM-only entry point into the production storage functions. */
#include "air6.h"
#include "stock-slot.h"
#include <stdio.h>
#include <string.h>
#include <unistd.h>

int main(void)
{
	struct air6_storage s;
	struct air6_fit fit;
	char uuid[37];
	if (air6_layout(&s, &slot_b)) return 1;
	int kernel = air6_open(&s.kernel), root = air6_open(&s.root);
	if (kernel < 0 || root < 0 || air6_identity(kernel, &s.kernel) ||
	    air6_unused(&s.kernel) || air6_unused(&s.root) ||
	    air6_fit_read(kernel, s.kernel.sectors * 512, &fit) || air6_root_valid(root, s.root.sectors) || air6_root_uuid(&s.root, uuid)) return 1;
	air6_fit_free(&fit);
	close(kernel); close(root);
	printf("%s %s %s\n", s.kernel.name, s.root.name, uuid);
	return 0;
}
