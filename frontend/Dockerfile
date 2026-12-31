# WorkAi 前端镜像：多阶段构建（Node 打包 → nginx 托管 + API 反向代理）
# 构建上下文为 frontend/，配套 frontend/.dockerignore 排除 node_modules / dist / android

# ---------- 阶段一：构建静态资源 ----------
# 与 package.json 的 engines（>=22.12.0）对齐：node:20 已 EOL，部分依赖（tar 8.2+）也要求 Node 22
FROM node:22-alpine AS build

WORKDIR /app

# 先装依赖，利用构建缓存
COPY package.json package-lock.json ./
RUN npm ci

COPY . .

# 容器内由 nginx 同源代理 /api，因此默认走相对路径
ARG VITE_API_BASE_URL=/api/v1
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL

RUN npm run build

# ---------- 阶段二：nginx 托管 ----------
FROM nginx:1.27-alpine

COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
# M5-B：安全头与 /api 反代公共片段（nginx.conf 按绝对路径 include）
COPY nginx-security-headers.conf /etc/nginx/snippets/security-headers.conf
COPY nginx-api-proxy.conf /etc/nginx/snippets/api-proxy.conf

EXPOSE 80

HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD wget -q -O /dev/null http://127.0.0.1/ || exit 1
