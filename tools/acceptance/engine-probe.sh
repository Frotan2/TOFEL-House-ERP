#!/usr/bin/env bash
set -uo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq >/dev/null 2>&1 || echo "apt-update=failed"
apt-get install -y -qq docker.io docker-compose-v2 >/dev/null 2>&1 || echo "apt-install=failed"
nohup dockerd -H unix:///var/run/docker.sock >/var/log/dockerd.log 2>&1 &
for _ in $(seq 1 60); do docker info >/dev/null 2>&1 && break; sleep 2; done
echo "engine=$(docker info --format '{{.OSType}}/{{.ServerVersion}}/{{.Driver}}')"
docker compose version 2>&1 || echo "compose-plugin=missing"
echo "--- pinned mariadb 11.8.9 ---"
if docker pull -q mariadb@sha256:2d2f4095530294735a857cfe22bb101e19b0849b416911c796ec4aa81b164a62 >/dev/null 2>&1; then echo "pull=ok"; else echo "pull=FAILED"; fi
docker run -d --name m3 -e MARIADB_ROOT_PASSWORD=x -v thtest3_db:/var/lib/mysql mariadb@sha256:2d2f4095530294735a857cfe22bb101e19b0849b416911c796ec4aa81b164a62 >/dev/null 2>&1
for _ in $(seq 1 40); do docker exec m3 mariadb -uroot -px -e 'select 1' >/dev/null 2>&1 && break; sleep 3; done
echo "mariadb-version=$(docker exec m3 mariadb -uroot -px -N -e 'select version()' 2>/dev/null || echo FAILED)"
echo "--- compose on a windows-backed project dir ---"
W=/mnt/c/thaccept-compose
rm -rf $W; mkdir -p $W/data
printf 'services:\n  t:\n    image: alpine\n    volumes:\n      - ./data:/data\n    command: sh -c "echo compose-ok > /data/x; cat /data/x"\n' > $W/docker-compose.yml
cd $W && docker compose up 2>&1 | tail -4
docker compose down >/dev/null 2>&1
echo "compose-write=$(cat $W/data/x 2>/dev/null || echo FAILED)"
