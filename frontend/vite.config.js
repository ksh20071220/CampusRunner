import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const backendExamples = fileURLToPath(new URL("../backend/examples", import.meta.url));
const frontendRoot = fileURLToPath(new URL(".", import.meta.url));

const adminAssets = new Map([
  ["verification-admin.html", "text/html"],
  ["verification-admin.css", "text/css"],
  ["verification-admin.js", "text/javascript"],
]);
const readAdminAsset = name => readFileSync(`${backendExamples}/${name}`);

// 배포 빌드(웹·안드로이드 앱)에만 넣는 콘텐츠 보안 정책. 개발 서버는 HMR 인라인 스크립트가 필요해 제외한다.
// 스크립트는 같은 출처만, 지도 타일은 OpenStreetMap만, API는 https(로컬 개발 서버 예외)만 허용한다.
const CONTENT_SECURITY_POLICY = [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob: https://*.tile.openstreetmap.org",
  "connect-src 'self' https: http://127.0.0.1:8080 http://localhost:8080",
  "font-src 'self' data:",
  "object-src 'none'",
  "base-uri 'none'",
  "form-action 'self'",
].join("; ");

const securityHeadersInHtml = {
  name: "campusrunner-csp",
  apply: "build",
  transformIndexHtml(html) {
    return html.replace(
      "<head>",
      // Referrer는 브라우저 기본값(출처만 전송)을 유지한다. OSM 타일 서버가 Referer를 요구한다.
      `<head>\n    <meta http-equiv="Content-Security-Policy" content="${CONTENT_SECURITY_POLICY}" />`,
    );
  },
};

export default defineConfig({
  plugins: [react(), securityHeadersInHtml, {
    name: "campusrunner-admin-page",
    configureServer(server) {
      server.middlewares.use((request, response, next) => {
        const name = request.url?.split("?")[0].slice(1);
        const type = adminAssets.get(name);
        if (!type || !["GET", "HEAD"].includes(request.method)) return next();
        response.setHeader("Content-Type", `${type}; charset=utf-8`);
        response.setHeader("X-Content-Type-Options", "nosniff");
        response.end(request.method === "HEAD" ? undefined : readAdminAsset(name));
      });
    },
    generateBundle() {
      for (const name of adminAssets.keys()) {
        this.emitFile({ type: "asset", fileName: name, source: readAdminAsset(name) });
      }
    },
  }],
  build: {
    target: "es2020",
    // 앱 코드만 바뀐 배포에서는 React 파일을 다시 받지 않도록 따로 묶는다(브라우저 캐시 재사용).
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (/node_modules[\\/](react|react-dom|scheduler)[\\/]/.test(id)) return "react";
          if (/node_modules[\\/]leaflet[\\/]/.test(id)) return "leaflet";
          return undefined;
        },
      },
    },
  },
  resolve: {
    alias: {
      // 백엔드 담당이 관리하는 API 클라이언트를 복사하지 않고 그대로 사용한다.
      "@campus-api": `${backendExamples}/api-client.js`,
    },
  },
  server: {
    host: "localhost",
    port: 5173,
    strictPort: true,
    fs: { allow: [frontendRoot, backendExamples] },
  },
  preview: { host: "localhost", port: 5173, strictPort: true },
});
