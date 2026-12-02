import { Suspense } from "react";
import { lazyScreen } from "../lib/lazy.js";

// 지도 라이브러리(Leaflet)는 번들에서 가장 크다. 지도가 실제로 보일 때만 불러온다.
const RouteMap = lazyScreen(() => import("./RouteMap.jsx"));

export default function LazyRouteMap(props) {
  const fallback = (
    <div className={`route-map ${props.className || ""}`}>
      <div className="route-map__empty">지도 불러오는 중…</div>
    </div>
  );
  return (
    <Suspense fallback={fallback}>
      <RouteMap {...props} />
    </Suspense>
  );
}
