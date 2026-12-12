const { contextBridge, ipcRenderer } = require('electron')

// 桌面精灵桥：渲染进程通过 window.petBridge 与主进程通信
contextBridge.exposeInMainWorld('petBridge', {
  move: (dx, dy) => ipcRenderer.send('pet:move', { dx, dy }),
  action: (name) => ipcRenderer.send('pet:action', name),
})

// Local Bridge（M2-C，LOCAL-BRIDGE §五）：九通道白名单，逐条声明——不做泛化转发。
// Web 形态没有这个对象：前端以 `window.workai` 是否存在判定桌面端可用（D-17）。
contextBridge.exposeInMainWorld('workai', {
  ping: () => ipcRenderer.invoke('bridge:ping'),
  roots: {
    list: () => ipcRenderer.invoke('roots:list'),
    add: () => ipcRenderer.invoke('roots:add'),
    remove: (id) => ipcRenderer.invoke('roots:remove', { id }),
  },
  fs: {
    list: (path, limit) => ipcRenderer.invoke('fs:list', { path, limit }),
    openPath: (path) => ipcRenderer.invoke('fs:open-path', { path }),
    showItem: (path) => ipcRenderer.invoke('fs:show-item', { path }),
    scan: (rootId, cursor, limit) => ipcRenderer.invoke('fs:scan', { rootId, cursor, limit }),
    // 提交确认（TD-33）：全部页提交成功后调用，才把本轮增量缓存落盘
    scanCommit: (rootId) => ipcRenderer.invoke('fs:scan-commit', { rootId }),
  },
  // 全局快捷键唤起（main.cjs globalShortcut → 'capture:focus'）；返回取消订阅函数
  onCaptureHotkey: (callback) => {
    const handler = () => callback()
    ipcRenderer.on('capture:focus', handler)
    return () => ipcRenderer.removeListener('capture:focus', handler)
  },
})