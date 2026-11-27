const { contextBridge, ipcRenderer } = require('electron')

// 桌面精灵桥：渲染进程通过 window.petBridge 与主进程通信
contextBridge.exposeInMainWorld('petBridge', {
  move: (dx, dy) => ipcRenderer.send('pet:move', { dx, dy }),
  action: (name) => ipcRenderer.send('pet:action', name),
})
