"""Poll the process tree under a root pid; report peak summed RSS and tree CPU.

Tree CPU is the sum over every pid seen of the last cputime observed for it, so it
is a lower bound (a pid's last <=0.25s before exit is missed). Used only to check
that /usr/bin/time's user+sys covers Chrome's helper processes.

Reformatted for ruff after the benchmark ran; the logic is unchanged.
"""

import subprocess
import sys
import time

root = int(sys.argv[1])


def cpu_s(t):
    # ps TIME: [[dd-]hh:]mm:ss.ss
    days = 0
    if "-" in t:
        d, t = t.split("-", 1)
        days = int(d)
    s = 0.0
    for p in (float(p) for p in t.split(":")):
        s = s * 60 + p
    return s + days * 86400


peak_rss = 0
peak_procs = 0
cpu = {}
while True:
    out = subprocess.run(
        ["ps", "-Ao", "pid=,ppid=,rss=,time="], capture_output=True, text=True
    ).stdout
    kids = {}
    info = {}
    for line in out.splitlines():
        f = line.split()
        if len(f) < 4:
            continue
        pid, ppid, rss = int(f[0]), int(f[1]), int(f[2])
        info[pid] = (rss, f[3])
        kids.setdefault(ppid, []).append(pid)
    if root not in info:
        break
    tree, stack = [], [root]
    while stack:
        p = stack.pop()
        tree.append(p)
        stack.extend(kids.get(p, []))
    rss = sum(info[p][0] for p in tree)
    peak_rss = max(peak_rss, rss)
    peak_procs = max(peak_procs, len(tree))
    for p in tree:
        cpu[p] = cpu_s(info[p][1])
    time.sleep(0.25)
print(
    f"peak_tree_rss_kb={peak_rss} peak_procs={peak_procs} "
    f"tree_cpu_s_lowerbound={sum(cpu.values()):.1f}"
)
