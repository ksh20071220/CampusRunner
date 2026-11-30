import { Capacitor, registerPlugin } from "@capacitor/core";

// 안드로이드 앱(Capacitor)에서만 쓰는 GPS 연결.
// navigator.geolocation과 같은 모양(watchPosition/clearWatch)으로 감싸서 RunTracker를 그대로 쓴다.
// backgroundMessage를 주면 플러그인이 "포그라운드 서비스 + 상단 알림"을 띄워
// 화면을 끄거나 홈 화면으로 나가도 위치를 계속 받는다.

const BackgroundGeolocation = registerPlugin("BackgroundGeolocation");

export const isNativeApp = () => Capacitor.isNativePlatform();

export class NativeBackgroundGeolocation {
  constructor({
    plugin = BackgroundGeolocation,
    title = "CampusRunner 러닝 측정 중",
    message = "화면을 꺼도 GPS 기록을 계속 저장해요. 끝나면 앱에서 러닝을 종료해 주세요.",
  } = {}) {
    this.plugin = plugin;
    this.title = title;
    this.message = message;
    this.nextId = 1;
    this.watchers = new Map(); // 내부 번호 -> { nativeId, cancelled }
    // RunTracker가 화면 복귀 때 watch를 다시 걸 필요가 없다는 표시.
    this.keepsRunningInBackground = true;
  }

  watchPosition(success, failure) {
    const id = this.nextId++;
    const entry = { nativeId: null, cancelled: false };
    this.watchers.set(id, entry);
    this.plugin
      .addWatcher(
        {
          backgroundTitle: this.title,
          backgroundMessage: this.message,
          requestPermissions: true,
          stale: false,
          distanceFilter: 0,
        },
        (location, error) => {
          if (entry.cancelled) return;
          if (error) {
            failure?.({ code: error.code === "NOT_AUTHORIZED" ? 1 : 2, message: error.message });
            return;
          }
          if (!location) return;
          success({
            timestamp: Number.isFinite(location.time) ? location.time : Date.now(),
            coords: {
              latitude: location.latitude,
              longitude: location.longitude,
              accuracy: location.accuracy,
              altitude: location.altitude,
              altitudeAccuracy: location.altitudeAccuracy,
              heading: location.bearing,
              speed: location.speed,
            },
          });
        },
      )
      .then((nativeId) => {
        entry.nativeId = nativeId;
        // 시작 응답보다 clearWatch가 먼저 오면 받자마자 정리한다.
        if (entry.cancelled) this.plugin.removeWatcher({ id: nativeId }).catch(() => {});
      })
      .catch((error) => {
        if (!entry.cancelled) failure?.({ code: 2, message: error?.message || "Could not start background GPS." });
      });
    return id;
  }

  clearWatch(id) {
    const entry = this.watchers.get(id);
    if (!entry) return;
    this.watchers.delete(id);
    entry.cancelled = true;
    if (entry.nativeId !== null) this.plugin.removeWatcher({ id: entry.nativeId }).catch(() => {});
  }

  openSettings() {
    return this.plugin.openSettings();
  }
}
