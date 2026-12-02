#!/usr/bin/env bash
# 새 코드 반영: git pull → 다시 빌드 → 재시작. DB·인증서는 볼륨에 남는다.
set -euo pipefail
cd "$(dirname "$0")"
git -C .. pull --ff-only
docker compose up -d --build
docker image prune -f >/dev/null
echo "업데이트 완료"
