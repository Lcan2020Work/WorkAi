# mobile → 已迁移至 frontend/android

W3 落地说明：Capacitor Android 原生工程已通过 `cap add android` 生成在 **`frontend/android/`**，Web 产物复用 `frontend/dist`，本目录仅保留此说明。

## 构建与运行（需 Android Studio / Android SDK）

```bash
cd frontend
npm run cap:sync      # = vue-tsc + vite build + cap sync（Web 产物拷入原生工程）
npm run cap:open      # 打开 Android Studio，Run 调试或 Build APK

# 命令行打包（已配置 SDK 环境变量时）
cd android
./gradlew assembleDebug
# APK：android/app/build/outputs/apk/debug/app-debug.apk
```

## 要点

- 配置：`frontend/capacitor.config.ts`（appId `com.workai.app`、appName `WorkAi`、webDir `dist`）。
- APP 内 API 地址：构建前注入 `VITE_API_BASE_URL` 指向后端局域网地址（如 `http://192.168.x.x:8000/api/v1`），否则 APP 内 `/api` 相对路径不可达；后端 CORS 已放行 `capacitor://localhost` / `https://localhost` 源。
- 离线：Service Worker 缓存静态壳，GET 走 NetworkFirst 缓存兜底；写操作失败自动进 IndexedDB 离线队列，联网后按序重放（侧栏显示待同步数）。
- 首次真机安装自签名 APK 需允许"未知来源"；正式发布需配置签名 keystore。
