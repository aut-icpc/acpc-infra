import sys
from collections import Counter
d=sys.stdin.buffer.read().split();n=int(d[0]);a=sorted(map(int,d[1:n+1]));c=Counter(a);print(sum(k*v for k,v in c.items()))
