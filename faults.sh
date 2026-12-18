#!/bin/bash
set -euo pipefail
cd /opt/cactus
source .env
image="$REGISTRY/api:$TAG"
for n in {1..120}; do
 if docker image inspect "$image" >/dev/null 2>&1 && docker compose ps --status running api -q | grep -q .; then break; fi
 sleep 5
done
db=$(docker run --rm -d --network none --memory 256m --tmpfs /var/lib/postgresql/data:rw,size=128m -e POSTGRES_HOST_AUTH_METHOD=trust postgres:16-alpine)
trap 'docker stop "$db" >/dev/null' EXIT
for n in {1..30}; do
 if docker exec "$db" pg_isready -h 127.0.0.1 -U postgres; then break; fi
 sleep 1
done
docker run --rm --cpus .45 --memory 420m --network container:"$db" --tmpfs /limited:rw,size=64k,mode=1777 -e BUCKET=fault-check -e AWS_ACCESS_KEY_ID=test -e AWS_SECRET_ACCESS_KEY=test -e JWT_KEY=disposable -e SQS_ENDPOINT=http://127.0.0.1:1 -e AWS_MAX_ATTEMPTS=1 -e DATABASE_URL=postgresql://postgres@127.0.0.1/postgres -v "$PWD/faults.py:/app/faults.py:ro" "$image" python -u faults.py
touch .faults-completed
