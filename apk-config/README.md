# APK 기본 서버 주소

`server-url.txt`에 적힌 주소가 `ci/android-apk` 브랜치에서 빌드하는 APK의 기본 서버가 된다.
주소가 바뀌면(phone-test.ps1 재실행 등) 이 파일만 고쳐서 푸시하면 새 APK가 `apk-builds` 브랜치에 올라온다.
파일을 지우면 주소 없이 빌드되고, 앱 로그인 화면에서 직접 입력한다.
