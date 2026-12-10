import re,sys,collections
def parse(f):
    s=open(f,encoding="utf-8",errors="replace").read()
    rows=re.findall(r'<tr class="(?:even|odd)">(.*?)</tr>',s,re.S)
    teams=[]
    for r in rows:
        cells=re.findall(r'<td class="(yes|firstYes|no|center|right|gold|silver|bronze|[^"]*)"[^>]*>(.*?)</td>',r,re.S)
        prob=[(c,v) for c,v in cells if re.fullmatch(r'\d+/(\d+|--)',v.strip())]
        teams.append([v.strip() for c,v in prob])
    return teams
for f in sys.argv[1:]:
    T=parse(f); T=[t for t in T if t]; n=len(T); P=len(T[0])
    print(f"\n== {f}: {n} teams, {P} problems")
    subs=collections.Counter()  # submissions per minute, wrong tries put at the solve minute (peak upper bound)
    best=None
    for p in range(P):
        times=[];att=0;tried=0
        for t in T:
            a,m=t[p].split("/"); a=int(a)
            if a: tried+=1
            att+=a
            if m!="--": times.append(int(m)); subs[int(m)]+=a
        times.sort()
        if best is None or len(times)>len(best[1]): best=(p,times,att,tried)
    p,times,att,tried=best
    print(f"most-solved problem {chr(65+p)}: solved {len(times)}/{n}, tried by {tried}, {att} submissions ({att/max(tried,1):.2f} per team)")
    for m in (5,10,15,20,30,45,60): print(f"  solved by minute {m:>2}: {sum(x<=m for x in times):>3} ({100*sum(x<=m for x in times)/n:4.1f}% of teams)")
    print("  first solve minute:",times[:1], " median:",times[len(times)//2])
    for w in (1,5,10):
        pk=max(sum(subs[m+i] for i in range(w)) for m in range(0,300))
        first=max(sum(subs[m+i] for i in range(w)) for m in range(0,30-w+1))
        print(f"  peak submissions in {w:>2} min (all problems, wrong tries at solve minute): {pk:>3}; within first 30 min: {first}")
