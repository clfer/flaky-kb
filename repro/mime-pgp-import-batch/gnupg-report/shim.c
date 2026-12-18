/* Force the 8-byte S2K salt gpg-agent uses in agent_protect() (gcry_create_nonce(iv, 20): 12-byte nonce + salt).
   FORCE_SALT: 8 chars, '_' stands for a space. Only acts inside gpg-agent. */
#include <string.h>
#include <stdlib.h>
#include <fcntl.h>
#include <unistd.h>
static int is_agent(void){char b[64]={0};int f=open("/proc/self/comm",O_RDONLY);if(f<0)return 0;read(f,b,63);close(f);return !strncmp(b,"gpg-agent",9);}
void gcry_create_nonce(void *buf, size_t n){
  unsigned char *p=buf; const char *s=getenv("FORCE_SALT");
  int f=open("/dev/urandom",O_RDONLY); read(f,p,n); close(f);
  if(n==20 && s && strlen(s)>=8 && is_agent()){
    p[0]=0x01;                       /* keep the nonce binary (printed as hex) */
    memcpy(p+12,s,8);
    for(int i=12;i<20;i++) if(p[i]=='_') p[i]=' ';
  }
}
