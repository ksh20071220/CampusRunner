# 1단계: 프런트엔드 빌드 (빌드 컨텍스트 = 저장소 루트. frontend가 backend/examples의 API 클라이언트를 가져온다)
FROM node:22-bookworm-slim AS build
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json frontend/
RUN cd frontend && npm ci --ignore-scripts --no-audit --no-fund
COPY backend/examples backend/examples
COPY frontend frontend
ARG VITE_API_BASE_URL
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL}
RUN cd frontend && npm run build

# 2단계: Caddy가 화면 파일을 내려주고 /api를 C 서버로 전달한다
FROM caddy:2-alpine
COPY deploy/Caddyfile /etc/caddy/Caddyfile
COPY --from=build /src/frontend/dist /srv
