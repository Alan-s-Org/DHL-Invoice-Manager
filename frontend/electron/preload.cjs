const { contextBridge, ipcRenderer } = require('electron')

// Expose protected methods to the renderer process
contextBridge.exposeInMainWorld('electronAPI', {
  platform: process.platform,
  isElectron: true,
  // Add any IPC methods you need here
  // Example: sendMessage: (channel, data) => ipcRenderer.send(channel, data)
})
