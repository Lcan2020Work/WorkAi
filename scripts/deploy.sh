#!/usr/bin/env bash
# WorkAi 生产发布脚本（M5-A 部署基线）：宿主执行，一次走完
#   构建新镜像 → 发布前备份（备份 API + sha256 清单）→ 迁移预览留档（--sql）→
#   在线迁移（新镜像 one-shot，旧容器仍在线）→ 替换容器 → /health/ready 等待 → 冒烟子集（只读探针）
# 任何一步失败即停；容器已被替换时自动回滚到上一版本镜像。
#
# 用法（在任意目录执行均可，脚本自行切到仓库根）：
#   scripts/deploy.sh <版本号>          例：scripts/deploy.sh 1.0.1
#
# 前置：
#   - 仓库根有 .env.prod（cp .env.prod.example .env.prod 后填写；不入库）
#   - JWT_SECRET 非空；compose.prod.yml 解析期也会强制校验
#   - 宿主已装 docker 与 docker compose v2 插件
#   - 旧实例要求 >= v1.0.0（备份 API 自 M4b-D 起提供）
#
# 可覆盖环境变量：
#   DEPLOY_ENV_FILE  生产环境文件（默认 .env.prod）
#   READY_TIMEOUT    等待 /health/ready 的秒数（默认 120）
set -Eeuo pipefail
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

VERSION="${1:-}"
if [[ -z "$VERSION" || "$VERSION" == "-h" || "$VERSION" == "--help" ]]; then
  echo "用法：scripts/deploy.sh <版本号>（例：scripts/deploy.sh 1.0.1）"
  exit 2
fi
ENV_FILE="${DEPLOY_ENV_FILE:-.env.prod}"
READY_TIMEOUT="${READY_TIMEOUT:-120}"
LOG_DIR="$ROOT/deploy-logs"
STAMP="$(date +%Y%m%d-%H%M%S)"
COMPOSE=(docker compose -f compose.prod.yml --env-file "$ENV_FILE")

log() { printf '\n[deploy %s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }
die() { printf '✗ %s\n' "$*" >&2; exit 1; }

# ── 0. 前置检查 ───────────────────────────────────────────────────────
[[ -f "$ENV_FILE" ]] || die "缺少 $ENV_FILE：先 cp .env.prod.example $ENV_FILE 并填好 JWT_SECRET 等"
if grep -q $'\r' "$ENV_FILE"; then
  die "$ENV_FILE 含 CRLF 换行（source 与 compose 解析都会出错）：先执行 sed -i 's/\r$//' $ENV_FILE"
fi
command -v docker >/dev/null 2>&1 || die "未找到 docker"
command -v curl >/dev/null 2>&1 || die "未找到 curl"
docker info >/dev/null 2>&1 || die "Docker daemon 不可用（未启动或当前用户无权限）"
docker compose version >/dev/null 2>&1 || die "缺少 docker compose 插件（v2）"

# .env.prod 变量带入 shell：脚本要读 WORKAI_HOST_PORT / AUTH_ENABLED；
# 同时 export WORKAI_VERSION 让 compose 按本次目标版本解析镜像 tag（shell 环境优先于 --env-file）。
set -a
# shellcheck disable=SC1090
. "$ENV_FILE"
set +a
[[ -n "${JWT_SECRET:-}" ]] || die "JWT_SECRET 为空：生产必须设置（例：openssl rand -hex 32）"
export WORKAI_VERSION="$VERSION"
HOST_PORT="${WORKAI_HOST_PORT:-8080}"
BASE_URL="http://127.0.0.1:${HOST_PORT}"

mkdir -p "$LOG_DIR" "$ROOT/backups"
chmod 700 "$LOG_DIR" "$ROOT/backups"

# 上一版本（回滚目标）：正在运行 backend 容器的镜像 tag
PREV_VERSION=""
if docker inspect workai-backend >/dev/null 2>&1; then
  PREV_IMAGE="$(docker inspect -f '{{.Config.Image}}' workai-backend 2>/dev/null || true)"
  case "$PREV_IMAGE" in
    workai-backend:*) PREV_VERSION="${PREV_IMAGE#workai-backend:}" ;;
  esac
fi
log "目标版本 $VERSION；上一版本 ${PREV_VERSION:-<无，视为首次部署>}"

wait_ready() {
  local deadline=$((SECONDS + READY_TIMEOUT))
  while (( SECONDS < deadline )); do
    if curl -fsS --max-time 3 "$BASE_URL/api/v1/health/ready" >/dev/null 2>&1; then
      return 0
    fi
    sleep 2
  done
  return 1
}

# 失败回滚：只在容器已被新版本替换（RECREATED=1）且存在上一版本时动作。
# 迁移只加列不删列（RELEASE 约定）：旧镜像跑新 schema 处于兼容窗口内可回切；
# 跨大版本不兼容时按 DEPLOYMENT「备份与库重建」人工用发布前备份恢复。
RECREATED=0
on_exit() {
  local code=$?
  trap - EXIT
  [[ $code -eq 0 ]] && return 0
  set +e
  if [[ "$RECREATED" == "1" && -n "$PREV_VERSION" ]]; then
    echo ""
    echo "✗ 发布失败（退出码 $code）：自动回滚到 $PREV_VERSION ..." >&2
    WORKAI_VERSION="$PREV_VERSION" "${COMPOSE[@]}" up -d --no-build --remove-orphans
    if wait_ready; then
      echo "↩ 已回滚到 $PREV_VERSION 且就绪；新版本问题见 $LOG_DIR 与 docker compose -f compose.prod.yml logs。" >&2
    else
      echo "!! 回滚后仍未就绪：请人工介入（docker compose -f compose.prod.yml --env-file $ENV_FILE logs --tail=100 backend）。" >&2
    fi
  else
    echo "✗ 发布中断（退出码 $code）：运行中的旧容器未被替换或无可回滚版本，保持现场。" >&2
  fi
  exit "$code"
}
trap on_exit EXIT

# ── 1. 构建（不触碰运行中的容器；失败时旧实例原样在线）─────────────────
log "1/7 构建镜像（workai-backend:$VERSION / workai-frontend:$VERSION）"
"${COMPOSE[@]}" build 2>&1 | tee "$LOG_DIR/build-$STAMP.log"

# ── 2. 发布前备份（备份 API：WAL 一致的 SQLite 快照 + sha256 清单）───────
log "2/7 发布前备份 → ./backups（pre-deploy-*.db + 清单）"
BACKUP_PY='from app.core.config import get_settings; from app.services.backup_service import create_backup; p = get_settings().sqlite_abspath; print("SKIP:数据库文件尚不存在（首次部署）") if not p.is_file() else print("BACKUP:" + create_backup(prefix="pre-deploy", actor_name="deploy.sh")["name"])'
if docker ps --format '{{.Names}}' | grep -qx 'workai-backend'; then
  # 旧容器在线：直接 exec 旧镜像里的备份逻辑（不经 HTTP，AUTH_ENABLED=true 也无需凭据）
  BACKUP_OUT="$(docker exec workai-backend python -c "$BACKUP_PY")"
else
  # 旧容器不在：用刚构建的新镜像 one-shot（备份逻辑与业务版本无关：sqlite3 Backup API）
  BACKUP_OUT="$("${COMPOSE[@]}" run --rm --no-deps -T backend python -c "$BACKUP_PY")"
fi
printf '%s\n' "$BACKUP_OUT"
case "$BACKUP_OUT" in
  *"BACKUP:"*) ;;
  *"SKIP:"*) ;;
  *) die "发布前备份未返回预期结果：$BACKUP_OUT" ;;
esac

# ── 3. 迁移预览留档（只读 --sql；不执行任何 DDL）────────────────────────
log "3/7 迁移预览（current → head --sql 留档 deploy-logs/）"
ALEMBIC=("${COMPOSE[@]}" run --rm --no-deps -T backend python -m alembic)
CURRENT_REV="$("${ALEMBIC[@]}" current 2>/dev/null | grep -Ev '^(INFO|DEBUG|WARNING|ERROR)' | grep -Eo '^[0-9A-Za-z_]+' | head -n1 || true)"
HEAD_REV="$("${ALEMBIC[@]}" heads 2>/dev/null | grep -Ev '^(INFO|DEBUG|WARNING|ERROR)' | grep -Eo '^[0-9A-Za-z_]+' | head -n1 || true)"
[[ -n "$HEAD_REV" ]] || die "无法从新镜像取得 alembic head 版本"

SNAP="$CURRENT_REV"
if [[ -z "$CURRENT_REV" ]]; then
  echo "  数据库未纳管或尚不存在：跳过迁移预览/升级（首次部署由后端启动建表并自动 stamp head）"
else
  echo "  当前迁移版本：$CURRENT_REV；目标 head：$HEAD_REV"
  if [[ "$CURRENT_REV" == "$HEAD_REV" ]]; then
    echo "  已在 head，无需迁移"
  else
    PREVIEW_FILE="$LOG_DIR/migrate-preview-$STAMP.sql"
    # --sql 只渲染 DDL：0002/0003 的读行数据段与部分索引 DDL 不渲染（DEPLOYMENT「迁移预览」已知限制），
    # 留档用于 review 增量结构，不直接当执行脚本。
    if ! "${ALEMBIC[@]}" upgrade "$CURRENT_REV:head" --sql > "$PREVIEW_FILE" 2> "$LOG_DIR/migrate-preview-$STAMP.err"; then
      cat "$LOG_DIR/migrate-preview-$STAMP.err" >&2 || true
      die "迁移预览生成失败（详见 $LOG_DIR/migrate-preview-$STAMP.err）"
    fi
    echo "  预览已留档：$PREVIEW_FILE（$(wc -l < "$PREVIEW_FILE") 行）"
  fi
fi

# ── 4. 在线迁移（新镜像 one-shot，旧容器仍在线）────────────────────────
if [[ -n "$SNAP" && "$CURRENT_REV" != "$HEAD_REV" ]]; then
  log "4/7 执行迁移（alembic upgrade head）"
  "${ALEMBIC[@]}" upgrade head 2>&1 | tee "$LOG_DIR/migrate-$STAMP.log"
else
  log "4/7 无需执行迁移，跳过"
fi

# ── 5. 替换容器（旧镜像保留在本地，供回滚/自动回滚）────────────────────
log "5/7 启动新版本容器（前端仅绑定 127.0.0.1:${HOST_PORT}）"
RECREATED=1
"${COMPOSE[@]}" up -d --no-build --remove-orphans

# ── 6. 等待就绪（整链：宿主回环 → frontend nginx → backend）────────────
log "6/7 等待 /health/ready（≤${READY_TIMEOUT}s）"
if ! wait_ready; then
  "${COMPOSE[@]}" logs --tail=80 backend > "$LOG_DIR/ready-fail-$STAMP.log" 2>&1 || true
  cat "$LOG_DIR/ready-fail-$STAMP.log" >&2
  die "就绪等待超时（${READY_TIMEOUT}s）"
fi
echo "  /health/ready 200"

# ── 7. 冒烟子集：只读探针，不写库（线上正式数据安全；造数全量冒烟留影子环境）──
log "7/7 冒烟子集（只读探针）"
SMOKE_LOG="$LOG_DIR/smoke-$STAMP.log"
smoke_fail=0
smoke_check() { # $1=标签 $2=实际 $3=期望
  if [[ "$2" == "$3" ]]; then
    echo "  PASS  $1" | tee -a "$SMOKE_LOG"
  else
    echo "  FAIL  $1（实际 $2，期望 $3）" | tee -a "$SMOKE_LOG"
    smoke_fail=1
  fi
}

# 7.1 健康检查 ＋ 版本对账：对外声称的版本必须等于本次部署版本
HEALTH_JSON="$(curl -fsS --max-time 5 "$BASE_URL/api/v1/health" || true)"
echo "  /api/v1/health → $HEALTH_JSON" | tee -a "$SMOKE_LOG"
if grep -Eq '"status" *: *"ok"' <<<"$HEALTH_JSON" && grep -Eq "\"version\" *: *\"$VERSION\"" <<<"$HEALTH_JSON"; then
  echo "  PASS  health status=ok 且 version=$VERSION" | tee -a "$SMOKE_LOG"
else
  echo "  FAIL  health 状态或版本不符（期望 version=$VERSION）" | tee -a "$SMOKE_LOG"
  smoke_fail=1
fi

# 7.2 就绪探针 JSON：status=ready（database + migrations 均 ok，503 时上面 wait_ready 已拦截）
READY_JSON="$(curl -fsS --max-time 5 "$BASE_URL/api/v1/health/ready" || true)"
if grep -Eq '"status" *: *"ready"' <<<"$READY_JSON"; then
  echo "  PASS  ready status=ready" | tee -a "$SMOKE_LOG"
else
  echo "  FAIL  ready 非 ready：$READY_JSON" | tee -a "$SMOKE_LOG"
  smoke_fail=1
fi

# 7.3 前端静态入口（nginx 托管）
INDEX_CODE="$(curl -sS --max-time 5 -o /dev/null -w '%{http_code}' "$BASE_URL/" || true)"
smoke_check "前端入口 GET / → 200" "$INDEX_CODE" "200"

# 7.4 同源反代链路：/api 经 nginx → backend（/auth/status 为公开探测，不依赖登录）
AUTH_JSON="$(curl -fsS --max-time 5 "$BASE_URL/api/v1/auth/status" || true)"
if [[ "${AUTH_ENABLED:-true}" == "true" ]]; then
  EXPECT_AUTH='"auth_enabled":true'
else
  EXPECT_AUTH='"auth_enabled":false'
fi
if grep -Eq "$EXPECT_AUTH" <<<"$AUTH_JSON"; then
  echo "  PASS  /api 反代链路可达且登录开关符合预期：$AUTH_JSON" | tee -a "$SMOKE_LOG"
else
  echo "  FAIL  /api 反代链路或登录开关异常：$AUTH_JSON（期望 $EXPECT_AUTH）" | tee -a "$SMOKE_LOG"
  smoke_fail=1
fi

# 7.5 鉴权生效性：AUTH_ENABLED=true 时未带 Bearer 访问业务接口必须 401
TASKS_CODE="$(curl -sS --max-time 5 -o /dev/null -w '%{http_code}' "$BASE_URL/api/v1/tasks?size=1" || true)"
if [[ "${AUTH_ENABLED:-true}" == "true" ]]; then
  smoke_check "未登录访问 /tasks → 401（鉴权生效）" "$TASKS_CODE" "401"
else
  smoke_check "未登录访问 /tasks → 200（单机模式）" "$TASKS_CODE" "200"
fi

[[ "$smoke_fail" == "0" ]] || die "冒烟子集未通过（详见 $SMOKE_LOG）"

trap - EXIT
log "✓ 发布完成：$VERSION 已就绪（$BASE_URL）。备份在 ./backups，预览与日志在 ./deploy-logs/"
echo "  回滚方式：改 .env.prod 的 WORKAI_VERSION=${PREV_VERSION:-<上一版本>} 后执行 docker compose -f compose.prod.yml --env-file .env.prod up -d --no-build"
