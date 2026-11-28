#!/usr/bin/env sh
set -eu

# Run on the host from the project directory. Keep backups outside Docker volumes.
backup_dir="${BACKUP_DIR:-./backups}"
compose_env_file="${1:-${COMPOSE_ENV_FILE:-.env.prod}}"
mkdir -p "$backup_dir"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
outfile="$backup_dir/analytics-$stamp.dump"
docker compose --env-file "$compose_env_file" -f docker-compose.yml -f docker-compose.prod.yml exec -T db \
  sh -ec 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$outfile"
test -s "$outfile"
echo "Created $outfile ($(wc -c < "$outfile" | tr -d ' ') bytes)"

# Optional retention: set BACKUP_KEEP_DAYS to a positive number.
if [ -n "${BACKUP_KEEP_DAYS:-}" ]; then
  find "$backup_dir" -type f -name 'analytics-*.dump' -mtime "+$BACKUP_KEEP_DAYS" -delete
fi
