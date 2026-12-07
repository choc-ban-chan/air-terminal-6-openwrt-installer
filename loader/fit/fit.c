/* SPDX-License-Identifier: GPL-2.0-only */
#include "fit.h"
#include <errno.h>
#include <fcntl.h>
#include <libfdt.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <zlib.h>
#include <sys/stat.h>
#ifdef __linux__
#include <linux/fs.h>
#include <sys/ioctl.h>
#endif

static int bad(const char *reason)
{
 fprintf(stderr, "Air6 FIT: %s\n", reason);
 return -1;
}

static int read_at(int fd, void *buffer, size_t size, off_t offset)
{
 size_t done = 0;
 while (done < size) {
  ssize_t n = pread(fd, (char *)buffer + done, size - done, offset + (off_t)done);
  if (n < 0 && errno == EINTR) continue;
  if (n <= 0) return -1;
  done += (size_t)n;
 }
 return 0;
}

static const char *string(const void *fdt, int node, const char *key)
{
 int length;
 const char *value = fdt_getprop(fdt, node, key, &length);
 if (!value || length < 2 || value[length - 1] ||
     memchr(value, 0, (size_t)length - 1)) return NULL;
 return value;
}

/* Resolve exact names, including unit addresses, without libfdt's prefix match. */
static int child(const void *fdt, int parent, const char *name)
{
 int node, found = -1;
 if (!name || strchr(name, '/')) return -1;
 fdt_for_each_subnode(node, fdt, parent) {
  if (strcmp(fdt_get_name(fdt, node, NULL), name)) continue;
  if (found >= 0) return -1;
  found = node;
 }
 return found;
}

static int equals(const void *fdt, int node, const char *key, const char *value)
{
 const char *actual = string(fdt, node, key);
 return actual && !strcmp(actual, value);
}

static const void *image(const void *fdt, int images, const char *name,
                        const char *type, size_t *size, int *compressed)
{
 int node = child(fdt, images, name), length;
 if (node < 0 || !equals(fdt,node,"type",type) ||
     !equals(fdt,node,"arch","arm64")) return NULL;
 const char *compression=string(fdt,node,"compression");
 if(!compression) return NULL;
 *compressed=!strcmp(compression,"gzip");
 if(strcmp(compression,"none") && (!*compressed || strcmp(type,"kernel"))) return NULL;
 if (!strcmp(type,"kernel") && !equals(fdt,node,"os","linux")) return NULL;
 const char *external[] = {"data-offset", "data-position", "data-size"};
 for (size_t i=0;i<sizeof(external)/sizeof(external[0]);i++)
  if (fdt_getprop(fdt,node,external[i],&length) || length != -FDT_ERR_NOTFOUND) return NULL;
 const void *data = fdt_getprop(fdt,node,"data",&length);
 if (!data || length <= 0) return NULL;
 *size = (size_t)length;
 return data;
}

static int unique_tree(const void *fdt, unsigned limit)
{
 int node=-1, depth=-1;
 unsigned count=0;
 while ((node=fdt_next_node(fdt,node,&depth))>=0) {
  if (depth<0) break;
  if (depth>=64 || ++count>limit) return -1;
  const char *name=fdt_get_name(fdt,node,NULL);
  if (!name || strlen(name)>=1024 || strchr(name,'/')) return -1;
  for (const unsigned char *p=(const void *)name;*p;p++) if(*p>127) return -1;
  const char *names[128];unsigned used=0;int property;
  fdt_for_each_property_offset(property,fdt,node) {
   int size;const char *key;
   if (!fdt_getprop_by_offset(fdt,property,&key,&size) || used==128 || strlen(key)>=1024) return -1;
   for (const unsigned char *p=(const void *)key;*p;p++) if(*p>127) return -1;
   for(unsigned i=0;i<used;i++) if(!strcmp(names[i],key)) return -1;
   names[used++]=key;
  }
  int child_node, previous;
  fdt_for_each_subnode(child_node,fdt,node) {
   fdt_for_each_subnode(previous,fdt,node) {
    if(previous==child_node) break;
    if(!strcmp(fdt_get_name(fdt,previous,NULL),fdt_get_name(fdt,child_node,NULL))) return -1;
   }
  }
 }
 return 0;
}

void air6_fit_free(struct air6_fit *fit)
{
 free(fit->kernel_buffer);
 free(fit->dtb_buffer);
 free(fit->blob);
 memset(fit,0,sizeof(*fit));
}

/* zlib validates the gzip CRC/trailer. Bound output independently of ISIZE. */
static int kernel_gunzip(struct air6_fit *fit)
{
 z_stream stream={0};
 size_t capacity=1024U*1024U;
 unsigned char *output=malloc(capacity);
 if(!output) return bad("cannot allocate gzip output");
 stream.next_in=(Bytef *)fit->kernel;stream.avail_in=(uInt)fit->kernel_size;
 if(inflateInit2(&stream,MAX_WBITS+16)!=Z_OK) {free(output);return bad("cannot initialize gzip decoder");}
 int status;
 for(;;) {
  if(stream.total_out==capacity) {
   if(capacity>AIR6_KERNEL_MAX) {status=Z_MEM_ERROR;break;}
   size_t next=capacity*2;
   if(next>AIR6_KERNEL_MAX+1U) next=AIR6_KERNEL_MAX+1U;
   void *grown=realloc(output,next);
   if(!grown) {status=Z_MEM_ERROR;break;}
   output=grown;capacity=next;
  }
  stream.next_out=output+stream.total_out;
  stream.avail_out=(uInt)(capacity-stream.total_out);
  status=inflate(&stream,Z_NO_FLUSH);
  if(status==Z_STREAM_END || status!=Z_OK) break;
 }
 size_t size=stream.total_out;
 int complete=status==Z_STREAM_END && stream.avail_in==0;
 inflateEnd(&stream);
 if(!complete || !size || size>AIR6_KERNEL_MAX) {
  free(output);return bad("invalid/truncated gzip, trailing data or expanded kernel exceeds RAM limit");
 }
 fit->kernel_buffer=output;fit->kernel=output;fit->kernel_size=size;
 return 0;
}

int air6_fit_read(int fd, uint64_t capacity, struct air6_fit *fit)
{
 unsigned char header[40];
 memset(fit,0,sizeof(*fit));
 if (capacity < sizeof(header) || read_at(fd,header,sizeof(header),0))
  return bad("truncated header");
 fdt32_t magic, length;
 memcpy(&magic,header,4);memcpy(&length,header+4,4);
 uint32_t size = fdt32_to_cpu(length);
 if (fdt32_to_cpu(magic)!=FDT_MAGIC || size < sizeof(header) ||
     size > AIR6_FIT_MAX || size > capacity) return bad("invalid header or FIT exceeds available capacity/RAM limit");
 struct stat st;
 if (fstat(fd,&st) || (!S_ISREG(st.st_mode) && !S_ISBLK(st.st_mode)) ||
     (S_ISREG(st.st_mode) && (uint64_t)st.st_size != size))
  return bad("inline FIT file length differs from header");
#ifdef __linux__
 if (S_ISBLK(st.st_mode)) {
  uint64_t actual;
  if (ioctl(fd,BLKGETSIZE64,&actual) || actual!=capacity)
   return bad("active block capacity differs from the declared extent");
 }
#endif
 fit->blob=malloc(size);fit->size=size;
 if (!fit->blob) return bad("cannot allocate FIT buffer");
 if (read_at(fd,fit->blob,size,0) || fdt_check_full(fit->blob,size) || unique_tree(fit->blob,4096)) goto malformed;
 const void *fdt=fit->blob;
 int configs=child(fdt,0,"configurations"), images=child(fdt,0,"images");
 int node, count=0;
 if (configs < 0 || images < 0) goto malformed;
 fdt_for_each_subnode(node,fdt,configs) count++;
 if (count != 1) { bad("exactly one configuration is supported");goto failed; }
 const char *def=string(fdt,configs,"default");
 int conf=child(fdt,configs,def);
 if (conf<0) goto malformed;
 const char *unsupported[]={"ramdisk","loadables","script","firmware","standalone"};
 for(size_t i=0;i<sizeof(unsupported)/sizeof(unsupported[0]);i++) {
  int n;
  if (fdt_getprop(fdt,conf,unsupported[i],&n) || n != -FDT_ERR_NOTFOUND) {
   bad("configuration contains unsupported payloads");goto failed;
  }
 }
 int kernel_compressed=0, dtb_compressed=0;
 fit->kernel=image(fdt,images,string(fdt,conf,"kernel"),"kernel",&fit->kernel_size,&kernel_compressed);
 fit->dtb=image(fdt,images,string(fdt,conf,"fdt"),"flat_dt",&fit->dtb_size,&dtb_compressed);
 if (!fit->kernel || !fit->dtb) {bad("missing references, unsupported compression or external image data");goto failed;}
 if (kernel_compressed && kernel_gunzip(fit)) goto failed;
 if (fit->kernel_size > AIR6_KERNEL_MAX || fit->kernel_size < 64 || memcmp((const char *)fit->kernel+56,"ARM\x64",4)) {
  bad("kernel is not an ARM64 Image");goto failed;
 }
 uint64_t image_memory=0;
 for(unsigned i=0;i<8;i++) image_memory|=(uint64_t)((const unsigned char *)fit->kernel)[16+i]<<(i*8);
 if(image_memory>AIR6_KERNEL_MAX) {bad("ARM64 Image memory size exceeds RAM limit");goto failed;}
 if (fit->dtb_size > AIR6_DTB_MAX) {bad("DTB exceeds RAM limit");goto failed;}
 fit->dtb_buffer=malloc(fit->dtb_size);
 if (!fit->dtb_buffer) {bad("cannot allocate DTB buffer");goto failed;}
 memcpy(fit->dtb_buffer,fit->dtb,fit->dtb_size);fit->dtb=fit->dtb_buffer;
 if (fdt_check_full(fit->dtb,fit->dtb_size) || unique_tree(fit->dtb,65536) ||
     fdt_node_check_compatible(fit->dtb,0,"softbank,air-terminal-6")) {
  bad("invalid or unsupported board DTB");goto failed;
 }
 int compatible_size;
 const char *compatible = fdt_getprop(fit->dtb, 0, "compatible", &compatible_size);
 if (!compatible || compatible_size < 1 || compatible[compatible_size - 1]) {
  bad("board compatible property is not a terminated string list");goto failed;
 }
 /* Hash/signature metadata is not an enrollment or boot-admission gate. */
 return 0;
malformed:
 bad("malformed FIT structure or default configuration");
failed:
 air6_fit_free(fit);return -1;
}

static int output(const char *directory, const char *name, const void *data, size_t size)
{
 char path[4096];
 int n=snprintf(path,sizeof(path),"%s/%s",directory,name);
 if(n<0 || (size_t)n>=sizeof(path)) return -1;
 int fd=open(path,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);
 if(fd<0) return -1;
 size_t done=0;
 while(done<size) {
  ssize_t written=write(fd,(const char *)data+done,size-done);
  if(written<0 && errno==EINTR) continue;
  if(written<=0) {close(fd);unlink(path);return -1;}
  done+=(size_t)written;
 }
 if(close(fd)) {unlink(path);return -1;}
 return 0;
}

int air6_fit_extract(const struct air6_fit *fit, const char *directory)
{
 if(output(directory,"Image",fit->kernel,fit->kernel_size) ||
    output(directory,"board.dtb",fit->dtb,fit->dtb_size)) return bad("cannot create extracted payload files");
 return 0;
}
