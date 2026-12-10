#include <stdio.h>
#include <stdlib.h>
static int cmp(const void*a,const void*b){long long x=*(long long*)a,y=*(long long*)b;return (x>y)-(x<y);}
int main(void){int n;if(scanf("%d",&n)!=1)return 0;long long*a=malloc(sizeof(long long)*n);for(int i=0;i<n;i++)scanf("%lld",&a[i]);qsort(a,n,sizeof a[0],cmp);long long s=0;for(int i=0;i<n;i++)s+=a[i];printf("%lld\n",s);}
