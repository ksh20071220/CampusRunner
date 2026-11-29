# 안드로이드 앱 (화면을 꺼도 러닝 측정)

웹 브라우저는 화면이 꺼지거나 홈 화면으로 나가면 GPS를 멈춘다. 그래서 같은 화면을 **Capacitor**로 감싼 안드로이드 앱을 만든다.
앱에서 러닝을 시작하면 상단에 **"CampusRunner 러닝 측정 중"** 알림이 뜨고(포그라운드 서비스), 화면을 꺼도 위치를 계속 기록한다.

- 플러그인: `@capacitor-community/background-geolocation`
- 연결 코드: `frontend/src/native/background-geolocation.js` (브라우저의 `navigator.geolocation`과 같은 모양이라 `RunTracker`를 그대로 쓴다)
- 안드로이드 프로젝트: `frontend/android/` (Android Studio로 연다)
- 웹(브라우저)으로 접속할 때는 이전과 똑같이 동작한다.

## 준비 (처음 한 번)

1. **Android Studio** 설치: <https://developer.android.com/studio> (JDK와 Android SDK가 함께 설치된다)
2. `frontend` 폴더에서 `npm install`

## 앱 빌드·설치

```
cd frontend
npm run android:sync     # 화면을 빌드해서 android 프로젝트에 복사
npm run android:open     # Android Studio로 열기
```

Android Studio에서 휴대폰을 USB로 연결(개발자 옵션 → USB 디버깅 켜기)하고 ▶ Run을 누른다.
APK 파일이 필요하면 Build → Build App Bundle(s) / APK(s) → Build APK(s).

화면 코드(`src/`)를 고친 뒤에는 `npm run android:sync`를 다시 실행하고 Run 한다.

## 서버 연결

앱 안의 화면 주소는 `https://localhost`이므로 서버 주소를 따로 알려줘야 한다.

1. PC에서 `.\phone-test.ps1` 실행 → 초록색 `https://○○○.trycloudflare.com` 주소가 나온다.
   (스크립트가 서버의 `CR_ALLOWED_ORIGIN`에 앱 주소 `https://localhost`도 함께 넣는다.)
2. 앱 로그인 화면 맨 아래 **서버 주소**에 그 주소를 넣고 "저장하고 다시 열기".
3. 터널 주소는 실행할 때마다 바뀐다. 바뀌면 로그인 화면의 "변경"에서 다시 넣는다.

고정 주소가 있으면 빌드할 때 `frontend/.env`에 `VITE_API_BASE_URL=https://내서버주소`를 넣어 기본값으로 쓸 수 있다.
정식 서버는 `CR_ALLOWED_ORIGIN="https://웹주소,https://localhost"`처럼 쉼표로 앱 주소를 함께 허용한다(최대 8개, 공백 없이).

## 권한과 휴대폰 설정

- 처음 러닝을 시작하면 **위치 권한**과 **알림 권한**을 묻는다. 위치는 "앱 사용 중에만 허용"이면 충분하다(알림이 떠 있는 동안은 사용 중으로 취급).
- 알림 권한을 거부해도 측정은 되지만 알림이 보이지 않을 수 있다.
- 삼성·샤오미 등은 배터리 절약 기능이 백그라운드 앱을 끌 수 있다. 오래 달릴 때는
  설정 → 애플리케이션 → CampusRunner → 배터리 → **제한 없음**으로 바꾼다.

## 한계

- iOS 앱은 Mac + Xcode가 있어야 만들 수 있어서 이번에는 안드로이드만 추가했다.
  (같은 플러그인이 iOS도 지원한다. `npx cap add ios` 후 Info.plist에 위치 권한 문구와 `UIBackgroundModes: location`을 넣으면 된다.)
- 이 PC에는 Android SDK가 없어 APK를 직접 빌드·실행해 보지는 못했다. 첫 빌드는 Android Studio에서 확인한다.
