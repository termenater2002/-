#!/bin/bash
set -euo pipefail
cd /opt/cactus
if test -f .restore-ok; then exit 0; fi
docker pull postgres:16-alpine
db=$(docker run --rm -d --network none --tmpfs /var/lib/postgresql/data:rw,size=192m -e POSTGRES_HOST_AUTH_METHOD=trust postgres:16-alpine)
trap 'docker stop "$db" >/dev/null' EXIT
for n in {1..30}; do
 if docker exec "$db" pg_isready -U postgres; then break; fi
 sleep 1
done
docker run --rm -v "$PWD/ca.pem:/app/ca.pem:ro" --env-file <(grep '^PG' api.env) postgres:16-alpine pg_dump --schema public --no-owner --no-acl -Fc | docker exec -i "$db" pg_restore --no-owner --no-acl --clean --if-exists -U postgres -d postgres --exit-on-error
docker exec "$db" psql -U postgres -Atc "select count(*) from species" | grep -qx 10
docker exec "$db" psql -U postgres -Atc "select count(*) from pg_tables where schemaname='public'" | grep -qx 14
touch .restore-ok
echo cactus-restore-ok
