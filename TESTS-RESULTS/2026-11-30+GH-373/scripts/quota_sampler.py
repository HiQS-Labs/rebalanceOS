#!/usr/bin/env python3
"""Read-only sampler for the GitHub quota question (review follow-up, 2026-11-30).
Logs to $OUT:  QUOTA lines every ~10 s; GH lines whenever a `gh` process is alive (1 Hz), with
its ancestor chain; NET lines for established TCP connections to api.github.com every ~15 s.
Touches nothing but its own log file. Usage: quota_sampler.py <out-file> <seconds>
"""

import datetime
import re
import socket
import subprocess
import sys
import time

out_path, duration = sys.argv[1], int(sys.argv[2])
log = open(out_path, "a", buffering=1)


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def procs():
    ps = subprocess.run(["ps", "-axo", "pid=,ppid=,etime=,command="], capture_output=True, text=True).stdout
    table = {}
    for line in ps.splitlines():
        parts = line.strip().split(None, 3)
        if len(parts) == 4:
            table[int(parts[0])] = (int(parts[1]), parts[2], parts[3])
    return table


def quota():
    r = subprocess.run(
        [
            "gh",
            "api",
            "rate_limit",
            "--jq",
            '.resources | "\\(.core.remaining) \\(.graphql.remaining) \\(.search.remaining)"',
        ],
        capture_output=True,
        text=True,
    )
    return r.stdout.strip() or f"ERR {r.stderr.strip()[:80]}"


def api_ips():
    try:
        return {a[4][0] for a in socket.getaddrinfo("api.github.com", 443)}
    except Exception:
        return set()


seen = set()
ips = api_ips()
t_start, t_quota, t_net = time.time(), 0.0, 0.0
while time.time() - t_start < duration:
    t = time.time()
    if t - t_quota >= 10:
        t_quota = t
        log.write(f"{now()} QUOTA {quota()}\n")
    if t - t_net >= 15:
        t_net = t
        try:
            ls = subprocess.run(
                ["lsof", "-nP", "-iTCP", "-sTCP:ESTABLISHED", "-Fn"], capture_output=True, text=True, timeout=20
            ).stdout
            procs_now, hits, cur = procs(), [], None
            for line in ls.splitlines():
                if line.startswith("p"):
                    cur = int(line[1:])
                elif line.startswith("n") and "->" in line:
                    peer = line[1:].split("->")[-1].rsplit(":", 1)[0].strip("[]")
                    if (
                        peer in ips
                        or peer.startswith("140.82.")
                        or peer.startswith("20.205.243.")
                        or peer.startswith("20.27.177.")
                        or peer.startswith("4.208.26.")
                        or peer.startswith("20.200.245.")
                    ):
                        cmd = procs_now.get(cur, (0, "", "?"))[2][:110]
                        hits.append(f"{cur}:{cmd}")
            if ips:
                log.write(f"{now()} NET api.github.com est={len(set(hits))} {sorted(set(hits))[:12]}\n")
            else:
                log.write(
                    f"{now()} NET api.github.com (resolve failed) github-range est={len(set(hits))} {sorted(set(hits))[:12]}\n"
                )
        except Exception as exc:
            log.write(f"{now()} NET ERR {type(exc).__name__}\n")
    table = procs()
    for pid, (ppid, etime, cmd) in table.items():
        first = cmd.split(" ", 1)[0].rsplit("/", 1)[-1]
        if first != "gh" or "rate_limit" in cmd:
            continue  # the sampler's own quota call
        chain, cur, depth = [], ppid, 0
        while cur in table and depth < 5:
            chain.append(f"{cur}:{table[cur][2][:160]}")
            cur, depth = table[cur][0], depth + 1
        key = (ppid, cmd[:200])
        if key in seen:
            continue
        seen.add(key)
        log.write(f"{now()} GH pid={pid} etime={etime} cmd={cmd[:300]!r}\n      chain={' <- '.join(chain)}\n")
    time.sleep(max(0.0, 1.0 - (time.time() - t)))
log.write(f"{now()} QUOTA {quota()} (final)\n")
log.write(f"{now()} END api_ips={sorted(ips)}\n")
