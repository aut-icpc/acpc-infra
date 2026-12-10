import time
def work():
    d = {}
    s = 0
    for i in range(400000):
        k = "k%d" % (i % 5000)
        d[k] = d.get(k, 0) + i
        s += len(k) * (i & 7)
    l = sorted(d.values(), reverse=True)
    t = [str(x)[::-1] for x in l]
    return s + len("".join(t))
best = 1e9
for _ in range(7):
    t0 = time.perf_counter(); work(); best = min(best, time.perf_counter() - t0)
print(f"{best:.4f}")
