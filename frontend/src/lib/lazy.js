import { lazy } from "react";

// 화면·지도처럼 큰 코드를 첫 화면에서 빼고 필요할 때 불러온다.
// 단, 러닝 중이나 저장 재시도 중에는 인터넷이 끊길 수 있으므로
// 첫 화면이 뜬 뒤 브라우저가 한가할 때 모두 미리 받아 둔다(preloadAll).
// 배포 직후 옛 파일 이름을 요청해 실패하면 한 번만 새로고침해서 새 파일을 받는다.

const loaders = [];
const RELOAD_FLAG = "campusrunner:chunk-reload";

function withRecovery(load) {
  return () =>
    load().then(
      (module) => {
        try { sessionStorage.removeItem(RELOAD_FLAG); } catch { /* 무시 */ }
        return module;
      },
      (error) => {
        let reloaded = false;
        try { reloaded = sessionStorage.getItem(RELOAD_FLAG) === "1"; } catch { /* 무시 */ }
        // 인터넷이 끊긴 상태에서 새로고침하면 화면 전체가 사라지므로, 연결돼 있을 때만 한다.
        if (!reloaded && navigator.onLine !== false) {
          try { sessionStorage.setItem(RELOAD_FLAG, "1"); } catch { /* 무시 */ }
          window.location.reload();
          return new Promise(() => {}); // 새로고침될 때까지 대기
        }
        throw error;
      },
    );
}

/** React.lazy와 같지만 preloadAll()로 미리 받을 수 있다. */
export function lazyScreen(load) {
  const recovering = withRecovery(load);
  let promise = null;
  const once = () => (promise ??= recovering().catch((error) => { promise = null; throw error; }));
  loaders.push(once);
  return lazy(once);
}

/** 첫 화면 표시 후 남은 화면 코드를 내려받는다. 실패해도 화면을 열 때 다시 시도한다. */
export function preloadAll() {
  const run = () => loaders.forEach((load) => load().catch(() => {}));
  if ("requestIdleCallback" in window) window.requestIdleCallback(run, { timeout: 3000 });
  else window.setTimeout(run, 1500);
}
