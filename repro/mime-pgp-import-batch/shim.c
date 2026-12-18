/* fix-34 injection. gpg-agent's agent_protect() (agent/protect.c) takes its nonce (12 bytes) and S2K salt (8 bytes)
   from gcry_create_nonce(iv, 20). In gpg-agent only, and only when FIX34_SALT is set, return a fixed binary nonce and
   the 8-byte salt FIX34_SALT, where "_" stands for a space (a space can't travel through php84.sh's DOCKER_OPTS).
   Build inside the image: gcc -shared -fPIC -o shim.so shim.c */
#include <string.h>
#include <stdlib.h>
#include <fcntl.h>
#include <unistd.h>
static int is_agent(void){char b[64]={0};int f=open("/proc/self/comm",O_RDONLY);if(f<0)return 0;read(f,b,63);close(f);return !strncmp(b,"gpg-agent",9);}
void gcry_create_nonce(void *buf, size_t n){
  unsigned char *p=buf; const char *s=getenv("FIX34_SALT");
  int f=open("/dev/urandom",O_RDONLY); read(f,p,n); close(f);
  if(n==20 && s && strlen(s)>=8 && is_agent()){
    for(int i=0;i<12;i++) p[i]=(unsigned char)(0x01+i*0x13);   /* non-printable: printed as #hex#, harmless */
    memcpy(p+12,s,8);
    for(int i=12;i<20;i++) if(p[i]=='_') p[i]=' ';
  }
}
