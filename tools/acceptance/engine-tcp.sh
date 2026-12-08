#!/usr/bin/env bash
# Re-expose the already-running engine on TCP so the Windows Docker client
# (used by product\host_lifecycle.py) can reach it. Logs to a file so the
# calling Windows process is never blocked by an inherited pipe.
set -u
pkill -f 'dockerd' >/dev/null 2>&1
sleep 3
setsid dockerd -H unix:///var/run/docker.sock -H tcp://0.0.0.0:2375 </dev/null >/var/log/dockerd.log 2>&1 &
for _ in $(seq 1 40); do
  if curl -fsS http://127.0.0.1:2375/_ping >/dev/null 2>&1; then break; fi
  sleep 2
done
{
  echo "listener=$(ss -ltn 2>/dev/null | grep -c 2375)"
  echo "ping=$(curl -s http://127.0.0.1:2375/_ping 2>&1 | head -c 40)"
} > /var/log/engine-tcp.txt 2>&1
