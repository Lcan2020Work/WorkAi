// 首屏前应用已保存的主题，避免闪烁。
// M5-B：从 index.html 内联脚本外置——CSP script-src 'self' 不允许内联脚本；
// 同步阻塞加载保证在首帧绘制前执行（勿改成 defer/async）。
try {
  var t = localStorage.getItem('workai-theme')
  document.documentElement.dataset.theme = t === 'light' ? 'light' : 'dark'
} catch {
  // 隐私模式等禁用 localStorage 时忽略：保持默认主题（html data-theme="dark"）
}
