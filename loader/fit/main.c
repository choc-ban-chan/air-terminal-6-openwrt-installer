/* SPDX-License-Identifier: GPL-2.0-only */
#include "fit.h"
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
int main(int argc,char **argv)
{
 if(argc!=3 && argc!=4) {fprintf(stderr,"usage: air6-fit FILE CAPACITY_BYTES [OUTPUT_DIRECTORY]\n");return 2;}
 char *end;errno=0;
 if(!*argv[2]) return 2;
 for(const char *p=argv[2];*p;p++) if(*p<'0' || *p>'9') return 2;
 uint64_t capacity=strtoull(argv[2],&end,10);
 if(errno || *end) return 2;
 FILE *temporary=NULL;
 int fd;
 if(!strcmp(argv[1],"-")) {
  temporary=tmpfile();
  if(!temporary) {perror("FIT RAM temporary file");return 1;}
  fd=fileno(temporary);uint64_t used=0;
  unsigned char buffer[32768];
  for(;;) {
   ssize_t n=read(STDIN_FILENO,buffer,sizeof(buffer));
   if(n<0 && errno==EINTR) continue;
   if(n<0) {perror("FIT input");fclose(temporary);return 1;}
   if(!n) break;
   if((uint64_t)n>capacity-used || (uint64_t)n>AIR6_FIT_MAX-used) {
    fprintf(stderr,"Air6 FIT: stream exceeds capacity/RAM limit\n");fclose(temporary);return 1;
   }
   if(fwrite(buffer,1,(size_t)n,temporary)!=(size_t)n) {fclose(temporary);return 1;}
   used+=(size_t)n;
  }
  if(fflush(temporary)) {fclose(temporary);return 1;}
 } else fd=open(argv[1],O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
 if(fd<0) {perror("FIT open");return 1;}
 struct air6_fit fit;
 int result=air6_fit_read(fd,capacity,&fit);
 if(temporary) fclose(temporary);else close(fd);
 if(result) return 1;
 if(argc==4) result=air6_fit_extract(&fit,argv[3]);
 else printf("%zu\n",fit.size);
 air6_fit_free(&fit);return result?1:0;
}
