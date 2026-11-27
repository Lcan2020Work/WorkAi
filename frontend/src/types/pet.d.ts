/** Electron preload 注入的桌面精灵桥（浏览器环境下为 undefined）。 */
interface PetBridge {
  /** 以屏幕像素增量移动精灵窗口。 */
  move(dx: number, dy: number): void
  /** 触发主进程动作：open-main / hide-pet / quit。 */
  action(name: string): void
}

interface Window {
  petBridge?: PetBridge
}
