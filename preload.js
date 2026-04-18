/**
 * Preload – exposes a safe API to the renderer (frontend HTML).
 * contextIsolation=true means window.electronAPI is the only bridge.
 */
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('electronAPI', {
  // App info
  getAppInfo: () => ipcRenderer.invoke('get-app-info'),

  // Native file dialogs
  showSaveDialog: (opts) => ipcRenderer.invoke('show-save-dialog', opts),
  showOpenDialog: (opts) => ipcRenderer.invoke('show-open-dialog', opts),

  // File system (write downloaded blobs natively)
  writeFile: (filePath, data, encoding) =>
    ipcRenderer.invoke('write-file', { filePath, data, encoding }),

  // Shell
  openPath:     (p)   => ipcRenderer.invoke('open-path', p),
  openExternal: (url) => ipcRenderer.invoke('open-external', url),

  // Listen for file-open events from menu
  onOpenFile: (callback) => ipcRenderer.on('open-file', (_, data) => callback(data)),

  // Platform info
  platform: process.platform,
  isDesktop: true,
});
