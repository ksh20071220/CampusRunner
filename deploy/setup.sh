#!/usr/bin/env bash
# 처음 한 번: .env 만들기 → 빌드·실행 → 관리자 계정 생성
# 사용: ./setup.sh campusrunner.duckdns.org
set -euo pipefail
cd "$(dirname "$0")"

domain="${1:-}"
if [[ -z "$domain" ]]; then
  echo "사용법: ./setup.sh <도메인>   예) ./setup.sh campusrunner.duckdns.org" >&2
  exit 1
fi
if [[ ! "$domain" =~ ^[A-Za-z0-9.-]+$ ]]; then
  echo "도메인에는 https:// 없이 이름만 적어 주세요." >&2
  exit 1
fi

if [[ -f .env ]]; then
  echo ".env가 이미 있어 그대로 사용합니다. (새로 만들려면 .env를 지우고 다시 실행)"
else
  umask 077
  token="$(openssl rand -hex 32)"
  cat > .env <<ENV
DOMAIN=$domain
CR_ALLOWED_ORIGIN=https://$domain,https://localhost
CR_ADMIN_TOKEN=$token
ENV
  echo ".env를 만들었습니다 (관리자 토큰 포함, 본인만 읽기 가능)."
fi

docker compose up -d --build
echo "서버를 시작했습니다. 인증서 발급에 1분 정도 걸릴 수 있어요."

./create-admin.sh || true
echo
echo "확인: https://$domain/health  →  화면: https://$domain"
