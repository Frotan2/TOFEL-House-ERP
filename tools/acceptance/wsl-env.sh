#!/usr/bin/env bash
# Shared fixture for the Windows acceptance jobs: bring up the exact Linux
# container engine the product uses (Docker inside the runner's WSL2), from a
# script file so no Windows/WSL console encoding can corrupt the output.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq docker.io docker-compose-v2 >/dev/null
nohup dockerd -H unix:///var/run/docker.sock >/var/log/dockerd.log 2>&1 &
for _ in $(seq 1 60); do docker info >/dev/null 2>&1 && break; sleep 2; done
docker info --format 'engine={{.OSType}}/{{.ServerVersion}}/{{.Driver}}'
docker compose version
