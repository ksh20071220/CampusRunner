# CampusRunner 운영 서버 배포 안내

웹 화면과 C API를 **고정 HTTPS 주소 하나**로 24시간 운영합니다. 안드로이드 앱도 이 주소를 씁니다.

```
휴대폰 앱 / 브라우저 ──HTTPS──▶ Caddy (인증서 자동 발급, 화면 파일, 압축·캐시)
                                   └─ /api, /health ─▶ C 서버 (127.0.0.1:8080) ─▶ SQLite
```

| 파일 | 역할 |
| --- | --- |
| `compose.yaml` | 웹(Caddy)·API(C 서버) 두 컨테이너와 데이터 볼륨 |
| `web.Dockerfile` | 프런트엔드 빌드 → Caddy 이미지에 넣기 |
| `Caddyfile` | HTTPS, `/api` 전달, 캐시·보안 헤더, 업로드 크기 제한 |
| `setup.sh` | 처음 한 번: `.env` 생성(관리자 토큰 자동) → 실행 → 관리자 계정 생성 |
| `create-admin.sh` | 운영진 계정(admin) 생성 / `--reset`으로 비밀번호 교체 |
| `backup.sh` | DB 백업 (14일 보관, cron 등록 예시 포함) |
| `update.sh` | `git pull` → 다시 빌드 → 재시작 |

---

## 1. 서버 만들기 (Oracle Cloud 무료 서버 기준)

1. <https://www.oracle.com/kr/cloud/free/> 가입. 신용카드 본인 확인이 있지만 **Always Free 자원만 쓰면 요금이 나가지 않습니다.** 홈 리전은 `South Korea Central (Seoul)` 또는 `Chuncheon`.
2. 컴퓨트 → 인스턴스 → **인스턴스 생성**
   - 이미지: **Ubuntu 24.04**
   - 셰이프: **Ampere (VM.Standard.A1.Flex) 2 OCPU / 12GB** 권장
     (자리가 없다는 "Out of capacity"가 뜨면 `VM.Standard.E2.1.Micro`(1GB)로 만들고 아래 3-0 스왑 설정을 꼭 하세요.)
   - SSH 키: "개인 키 저장"으로 내려받아 잘 보관 (팀 공유 시 안전한 경로로)
3. 인스턴스 화면의 **공인 IP 주소**를 메모합니다.
4. 인스턴스의 서브넷 → 보안 목록 → **수신 규칙 추가**
   - 소스 `0.0.0.0/0`, TCP, 대상 포트 `80`
   - 소스 `0.0.0.0/0`, TCP, 대상 포트 `443`
   - 소스 `0.0.0.0/0`, UDP, 대상 포트 `443` (HTTP/3, 선택)

> AWS Lightsail(월 약 5달러, 첫 3개월 무료 요금제 있음)도 같은 방법으로 됩니다. 방화벽에서 80/443을 열고 2장부터 진행하세요.

## 2. 무료 도메인 연결 (DuckDNS)

이미 도메인이 있으면 A 레코드를 서버 공인 IP로 지정하고 넘어가세요.

1. <https://www.duckdns.org> 에 GitHub 계정으로 로그인
2. 원하는 이름(예: `campusrunner`)을 추가 → **current ip**에 서버 공인 IP 입력 → update ip
3. 이제 주소는 `campusrunner.duckdns.org` 입니다. 확인: PC에서 `nslookup campusrunner.duckdns.org`

## 3. 서버 설치

PC에서 접속: `ssh -i 내려받은키.key ubuntu@서버공인IP`

### 3-0. (1GB 서버만) 스왑 2GB 추가 — 프런트엔드 빌드 메모리 부족 방지

```sh
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

### 3-1. Oracle Ubuntu 내부 방화벽 열기

Oracle의 Ubuntu 이미지는 보안 목록과 **별도로** 서버 안 iptables가 80/443을 막습니다. 이걸 빠뜨리면 인증서 발급이 실패합니다.

```sh
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
sudo iptables -I INPUT 6 -m state --state NEW -p udp --dport 443 -j ACCEPT
sudo netfilter-persistent save
```

### 3-2. Docker 설치

```sh
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
exit   # 다시 ssh로 접속해야 docker 그룹이 적용됩니다
```

### 3-3. 코드 받고 실행

```sh
git clone https://github.com/ksh20071220/CampusRunner.git
cd CampusRunner/deploy
./setup.sh campusrunner.duckdns.org
```

처음 빌드는 C 서버 테스트까지 돌려서 5~10분 걸립니다. 끝나면:

- `https://campusrunner.duckdns.org/health` → `{"status":"ok"}`
- `https://campusrunner.duckdns.org` → 로그인 화면
- 운영진 계정: 서버의 `~/campusrunner-admin.txt` (`cat ~/campusrunner-admin.txt`). 로그인 화면에서 아이디 `admin`으로 로그인하면 학교 인증 심사 화면이 열립니다.

### 3-4. 매일 자동 백업

```sh
crontab -e
# 맨 아래에 추가 (매일 새벽 4시, 서버 시간은 UTC이므로 한국 시간 13시)
0 4 * * * /home/ubuntu/CampusRunner/deploy/backup.sh >> /home/ubuntu/campusrunner-backup.log 2>&1
```

백업 파일은 `deploy/backups/`에 쌓이고 14일 지난 것은 지워집니다. 서버 장애에 대비해 가끔 PC로 내려받아 두세요:
`scp -i 키.key ubuntu@서버IP:CampusRunner/deploy/backups/campus-*.sqlite3 .`
백업에는 인증 사진과 로그인 세션이 빠집니다(개인정보 보호). 복원 방법은 `backend/README.md` 8장.

## 4. 운영 중 자주 쓰는 명령 (`deploy` 폴더에서)

| 하고 싶은 일 | 명령 |
| --- | --- |
| 상태 보기 | `docker compose ps` |
| 로그 보기 | `docker compose logs -f --tail 100` |
| 새 코드 반영 | `./update.sh` |
| 재시작 | `docker compose restart` |
| 중지 | `docker compose down` (데이터는 볼륨에 남음) |
| 관리자 비밀번호 교체 | `./create-admin.sh --reset` |

> `docker compose down -v`는 **DB와 인증서 볼륨까지 지웁니다.** 쓰지 마세요.

## 5. 앱 담당 팀원에게 전달할 것

1. **서버 주소**: `https://campusrunner.duckdns.org` (끝에 `/` 없이)
2. 앱 빌드 시 `frontend/.env`에 `VITE_API_BASE_URL=https://campusrunner.duckdns.org`를 넣고 `npm run android:sync` → 안드로이드 스튜디오에서 빌드.
   (이미 설치된 앱은 앱 안 서버 주소 설정에서 바꿔도 됩니다.)
3. 서버는 앱의 화면 주소 `https://localhost`를 이미 허용합니다(`.env`의 `CR_ALLOWED_ORIGIN`). 다른 주소에서 접속하는 화면을 추가하면 이 값에 쉼표로 덧붙이고 `docker compose up -d`.

## 6. 웹 최적화 내용 (이 배포에 포함)

- **화면별 코드 분리**: 로그인·홈만 처음에 받고 러닝·기록·순위·인증 화면은 따로 받습니다. 로그인 직후 브라우저가 한가할 때 나머지를 미리 받아 두므로, 러닝 중 인터넷이 끊겨도 결과·기록 화면이 열립니다.
- **지도(Leaflet) 지연 로딩**: 번들에서 가장 큰 지도 코드는 지도가 보일 때만 받습니다.
- **React 별도 파일**: 앱 코드만 바뀐 배포에서는 React를 다시 받지 않습니다.
- **배포 직후 옛 파일 요청 대비**: 새 버전 배포 뒤 열려 있던 화면이 사라진 옛 파일을 요청하면 한 번 새로고침해서 새 파일을 받습니다.
- **서버 압축·캐시**: zstd/gzip 압축, 해시가 붙은 `/assets/*`는 1년 캐시, `index.html`은 매번 확인(배포 즉시 반영).

## 7. 문제 해결

| 증상 | 확인 |
| --- | --- |
| 인증서 발급 실패 (`docker compose logs web`에 acme 오류) | DuckDNS IP가 서버 공인 IP인지, 보안 목록과 3-1 iptables에서 80/443이 열렸는지 |
| 화면은 뜨는데 로그인·가입이 "서버 연결 실패" | `docker compose logs api`, `https://주소/health` |
| 앱에서만 연결 실패 | 앱 빌드에 넣은 주소가 `https://`로 시작하고 끝에 `/`가 없는지, `.env`의 `CR_ALLOWED_ORIGIN`에 `https://localhost`가 있는지 |
| 빌드 중 `Killed` | 메모리 부족 → 3-0 스왑 추가 |
| `.env` 값을 바꿨는데 반영 안 됨 | `docker compose up -d --build` (주소를 바꾸면 화면도 다시 빌드해야 함) |
