# mobile（W3 启用）

Capacitor 壳工程占位目录：第 3 周在此初始化原生打包工程，Web 产物复用 `../frontend/dist`。

规划命令（W3 执行）：

```bash
npm i @capacitor/core @capacitor/cli @capacitor/android
npx cap init WorkAi com.workai.app --web-dir=../frontend/dist
npx cap add android
npm --prefix ../frontend run build
npx cap sync
npx cap open android
```

约定：APP 内 API 地址通过 `VITE_API_BASE_URL` 注入（局域网或公网网关）；离线写入队列见 docs/ROADMAP.md W3。
