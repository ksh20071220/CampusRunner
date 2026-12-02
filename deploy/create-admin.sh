#!/usr/bin/env bash
# 운영진 관리자 계정(admin)을 만든다. 비밀번호는 ~/campusrunner-admin.txt (본인만 읽기)에 저장한다.
# 이미 있으면 실패하며, 비밀번호를 바꾸려면 ./create-admin.sh --reset
set -euo pipefail
cd "$(dirname "$0")"

file="$HOME/campusrunner-admin.txt"
mode="--create-admin"
if [[ "${1:-}" == "--reset" ]]; then
  mode="--reset-admin-password"
elif [[ -e "$file" ]]; then
  echo "$file 이 이미 있습니다. 비밀번호를 새로 만들려면 ./create-admin.sh --reset" >&2
  exit 1
fi

password="$(openssl rand -base64 24 | tr '+/' '-_')"
# 서버가 막 켜진 직후라면 DB가 준비될 때까지 잠시 기다린다.
for _ in $(seq 1 20); do
  docker compose exec -T api true 2>/dev/null && break
  sleep 1
done
printf '%s\n' "$password" | docker compose exec -T api campus_server "$mode" /data/campus.sqlite3 admin

umask 077
printf 'Username: admin\nPassword: %s\n' "$password" > "$file"
echo "관리자 계정 준비 완료. 아이디·비밀번호: $file"
