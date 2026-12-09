#!/usr/bin/env bash
# Acceptance fixture: the Linux container engine for the Windows runner.
# The engine listens on the unix socket (used inside WSL) and on TCP loopback
# so the Windows Docker client - the same CLI the Setup uses - can reach it.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq docker.io docker-compose-v2 iproute2 >/dev/null
# Stop any engine started by the image's own service, then relaunch with TCP.
if command -v service >/dev/null 2>&1; then service docker stop >/dev/null 2>&1 || true; fi
if [ -f /var/run/docker.pid ]; then kill "$(cat /var/run/docker.pid)" >/dev/null 2>&1 || true; fi
pkill -9 -x dockerd >/dev/null 2>&1 || true
for _ in $(seq 1 15); do
  pgrep -x dockerd >/dev/null 2>&1 || break
  sleep 1
done
rm -f /var/run/docker.pid
sleep 1
setsid dockerd -H unix:///var/run/docker.sock -H tcp://127.0.0.1:2375 \
  </dev/null >/var/log/dockerd.log 2>&1 &
for _ in $(seq 1 60); do
  docker info >/dev/null 2>&1 && break
  sleep 2
done
{
  echo "engine=$(docker info --format '{{.OSType}}/{{.ServerVersion}}/{{.Driver}}' 2>&1)"
  echo "listener=$(ss -ltn 2>/dev/null | grep -c 2375)"
  echo "unix-ping=$(curl -s --unix-socket /var/run/docker.sock http://localhost/_ping 2>&1 | head -c 40)"
  echo "tcp-ping=$(curl -s http://127.0.0.1:2375/_ping 2>&1 | head -c 40)"
  docker compose version 2>&1 | head -2
  tail -5 /var/log/dockerd.log 2>/dev/null
} > /var/log/engine-ready.txt 2>&1
cat /var/log/engine-ready.txt
