#!/usr/bin/env bash
# DB 백업 (인증 사진·로그인 세션은 제외된다. backend/tools/backup.py 참고)
# 사용: ./backup.sh            → deploy/backups/campus-YYYYMMDD-HHMM.sqlite3
# 매일 새벽 4시 자동 실행 예: crontab -e 후
#   0 4 * * * /home/ubuntu/CampusRunner/deploy/backup.sh >> /home/ubuntu/campusrunner-backup.log 2>&1
set -euo pipefail
cd "$(dirname "$0")"

keep_days="${KEEP_DAYS:-14}"
mkdir -p backups
chmod 700 backups
name="campus-$(date +%Y%m%d-%H%M).sqlite3"
volume="$(docker compose config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["volumes"]["campus-data"]["name"])' 2>/dev/null || echo campusrunner_campus-data)"

docker run --rm \
  -v "$volume:/data" \
  -v "$PWD/backups:/backups" \
  -v "$PWD/../backend/tools:/tools:ro" \
  python:3.12-slim sh -c 'python -I /tools/backup.py /data/campus.sqlite3 "/backups/$1" && chown "$2" "/backups/$1"' \
  backup "$name" "$(id -u):$(id -g)"

find backups -name 'campus-*.sqlite3' -mtime +"$keep_days" -delete
echo "백업 완료: deploy/backups/$name"
