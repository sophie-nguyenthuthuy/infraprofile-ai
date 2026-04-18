/**
 * InfraProfile AI – Electron Main Process
 * Spawns the FastAPI Python backend on a free port,
 * then opens the frontend in a BrowserWindow.
 */

const { app, BrowserWindow, Menu, shell, dialog, ipcMain, Tray, nativeImage } = require('electron');
const { spawn, execSync } = require('child_process');
const path  = require('path');
const fs    = require('fs');
const http  = require('http');
const net   = require('net');
const os    = require('os');

// ── Config ───────────────────────────────────────────────────────────────────
const APP_NAME    = 'InfraProfile AI';
const BACKEND_PORT_START = 8700;   // start searching from here
const BACKEND_HOST       = '127.0.0.1';
const SPLASH_TIMEOUT_MS  = 12000;  // max wait for backend

let mainWindow  = null;
let splashWin   = null;
let tray        = null;
let backendProc = null;
let backendPort = BACKEND_PORT_START;
let backendReady = false;

// ── Paths ────────────────────────────────────────────────────────────────────
const isDev     = !app.isPackaged;
const rootDir   = isDev
  ? path.join(__dirname)
  : path.join(process.resourcesPath);

const backendDir  = path.join(rootDir, 'backend');
const frontendDir = path.join(rootDir, 'frontend');
const assetsDir   = path.join(__dirname, 'assets');

// Python: packaged app bundles a venv, dev uses system python
function getPython() {
  // 1. Bundled venv (created by build script)
  const bundledPy = path.join(rootDir, 'venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python3');
  if (fs.existsSync(bundledPy)) return bundledPy;
  // 2. System python3
  try { execSync('python3 --version', {stdio:'ignore'}); return 'python3'; } catch {}
  try { execSync('python --version',  {stdio:'ignore'}); return 'python'; }  catch {}
  return null;
}

// ── Free port finder ─────────────────────────────────────────────────────────
function findFreePort(start) {
  return new Promise((resolve, reject) => {
    let port = start;
    const tryPort = () => {
      const srv = net.createServer();
      srv.listen(port, BACKEND_HOST, () => {
        srv.close(() => resolve(port));
      });
      srv.on('error', () => { port++; if (port > start + 100) reject(new Error('No free port')); else tryPort(); });
    };
    tryPort();
  });
}

// ── Poll backend until ready ─────────────────────────────────────────────────
function waitForBackend(port, timeout) {
  return new Promise((resolve, reject) => {
    const deadline = Date.now() + timeout;
    const check = () => {
      http.get(`http://${BACKEND_HOST}:${port}/health`, res => {
        if (res.statusCode === 200) resolve(port);
        else retry();
      }).on('error', retry);
    };
    const retry = () => {
      if (Date.now() > deadline) reject(new Error('Backend timeout'));
      else setTimeout(check, 400);
    };
    check();
  });
}

// ── Splash window ────────────────────────────────────────────────────────────
function createSplash() {
  splashWin = new BrowserWindow({
    width: 480, height: 300,
    frame: false, transparent: true,
    alwaysOnTop: true, resizable: false,
    webPreferences: { nodeIntegration: false },
  });
  splashWin.loadFile(path.join(__dirname, 'splash.html'));
  splashWin.center();
}

function setSplashStatus(msg) {
  if (splashWin && !splashWin.isDestroyed()) {
    splashWin.webContents.executeJavaScript(
      `document.getElementById('status') && (document.getElementById('status').textContent = ${JSON.stringify(msg)})`
    ).catch(() => {});
  }
}

// ── Main window ──────────────────────────────────────────────────────────────
function createMainWindow(port) {
  mainWindow = new BrowserWindow({
    width: 1400, height: 860,
    minWidth: 960, minHeight: 600,
    show: false,
    title: APP_NAME,
    icon: path.join(assetsDir, process.platform === 'win32' ? 'icon.ico' : 'icon.png'),
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      webSecurity: false,   // allow local file:// + localhost API calls
    },
  });

  // Patch the API base URL in the frontend
  const frontendIndex = path.join(frontendDir, 'index.html');
  let html = fs.readFileSync(frontendIndex, 'utf8');
  // Replace API constant with the actual port
  html = html.replace(
    /const API\s*=\s*['"`]http:\/\/localhost:\d+['"`]/g,
    `const API = 'http://${BACKEND_HOST}:${port}'`
  ).replace(
    /const API\s*=\s*['"`]http:\/\/localhost['"`]/g,
    `const API = 'http://${BACKEND_HOST}:${port}'`
  );

  // Write patched HTML to a temp file
  const tmpHtml = path.join(os.tmpdir(), 'infraprofile_app.html');
  fs.writeFileSync(tmpHtml, html, 'utf8');
  mainWindow.loadFile(tmpHtml);

  mainWindow.once('ready-to-show', () => {
    if (splashWin && !splashWin.isDestroyed()) {
      splashWin.close();
      splashWin = null;
    }
    mainWindow.show();
    mainWindow.focus();
    if (isDev) mainWindow.webContents.openDevTools({ mode: 'detach' });
  });

  mainWindow.on('closed', () => { mainWindow = null; });

  // Open external links in browser, not in app
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith('http') && !url.includes(BACKEND_HOST)) {
      shell.openExternal(url);
      return { action: 'deny' };
    }
    return { action: 'allow' };
  });

  buildMenu(port);
}

// ── Application menu ─────────────────────────────────────────────────────────
function buildMenu(port) {
  const template = [
    {
      label: 'File',
      submenu: [
        { label: 'Mở Excel (.xlsx)...', accelerator: 'CmdOrCtrl+O',
          click: () => openFile('excel') },
        { label: 'Mở DXF (.dxf)...', accelerator: 'CmdOrCtrl+Shift+O',
          click: () => openFile('dxf') },
        { type: 'separator' },
        { label: 'Thoát', role: 'quit' },
      ],
    },
    {
      label: 'Xem',
      submenu: [
        { label: 'Phóng to', role: 'zoomIn', accelerator: 'CmdOrCtrl+=' },
        { label: 'Thu nhỏ', role: 'zoomOut', accelerator: 'CmdOrCtrl+-' },
        { label: 'Kích thước gốc', role: 'resetZoom', accelerator: 'CmdOrCtrl+0' },
        { type: 'separator' },
        { label: 'Toàn màn hình', role: 'togglefullscreen', accelerator: 'F11' },
        { type: 'separator' },
        { label: 'Tải lại', role: 'reload', accelerator: 'CmdOrCtrl+R' },
        ...(isDev ? [{ label: 'DevTools', role: 'toggleDevTools', accelerator: 'F12' }] : []),
      ],
    },
    {
      label: 'API',
      submenu: [
        { label: `Backend: http://${BACKEND_HOST}:${port}`,
          enabled: false },
        { label: 'Mở Swagger UI',
          click: () => shell.openExternal(`http://${BACKEND_HOST}:${port}/docs`) },
        { label: 'Kiểm tra kết nối',
          click: () => checkHealth(port) },
      ],
    },
    {
      label: 'Trợ giúp',
      submenu: [
        { label: `${APP_NAME} v5.0`, enabled: false },
        { type: 'separator' },
        { label: 'Báo lỗi / Góp ý',
          click: () => shell.openExternal('https://github.com/infraprofile-ai/issues') },
        { label: 'Thông tin',
          click: () => dialog.showMessageBox(mainWindow, {
            type: 'info', title: APP_NAME,
            message: `${APP_NAME} v5.0`,
            detail: [
              'Ứng dụng tự động dựng trắc dọc theo tuyến',
              '',
              'Backend: FastAPI (Python)',
              'Frontend: HTML/Canvas',
              `API Port: ${port}`,
              '',
              'Phases: Excel · CAD · GIS · OCR · Validation · BOQ · Auth',
            ].join('\n'),
          })
        },
      ],
    },
  ];

  if (process.platform === 'darwin') {
    template.unshift({ label: app.name, submenu: [
      { role: 'about' }, { type: 'separator' }, { role: 'quit' }
    ]});
  }

  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

// ── File open helpers ─────────────────────────────────────────────────────────
function openFile(type) {
  const filters = type === 'excel'
    ? [{ name: 'Excel', extensions: ['xlsx','xls'] }]
    : [{ name: 'DXF', extensions: ['dxf','dwg'] }];
  const paths = dialog.showOpenDialogSync(mainWindow, { filters, properties: ['openFile'] });
  if (paths && paths[0]) {
    mainWindow.webContents.send('open-file', { type, path: paths[0] });
  }
}

async function checkHealth(port) {
  try {
    const res = await new Promise((resolve, reject) => {
      http.get(`http://${BACKEND_HOST}:${port}/health`, res => {
        let d = ''; res.on('data', c => d+=c); res.on('end', () => resolve(JSON.parse(d)));
      }).on('error', reject);
    });
    dialog.showMessageBox(mainWindow, {
      type: 'info', title: 'Backend OK',
      message: `Backend đang chạy trên port ${port}`,
      detail: JSON.stringify(res, null, 2),
    });
  } catch(e) {
    dialog.showErrorBox('Backend Error', `Không kết nối được backend: ${e.message}`);
  }
}

// ── Backend spawn ─────────────────────────────────────────────────────────────
function spawnBackend(port) {
  const python = getPython();
  if (!python) {
    dialog.showErrorBox('Python không tìm thấy',
      'Cần cài Python 3.9+ để chạy backend.\nTải tại: https://python.org');
    app.quit();
    return;
  }

  const env = {
    ...process.env,
    PYTHONPATH: backendDir,
    PYTHONDONTWRITEBYTECODE: '1',
    PYTHONUNBUFFERED: '1',
    INFRAPROFILE_DB: path.join(app.getPath('userData'), 'infraprofile.db'),
  };

  const args = [
    '-m', 'uvicorn', 'main:app',
    '--host', BACKEND_HOST,
    '--port', String(port),
    '--log-level', isDev ? 'info' : 'warning',
  ];

  console.log(`[Backend] Spawning: ${python} ${args.join(' ')}`);
  console.log(`[Backend] CWD: ${backendDir}`);

  backendProc = spawn(python, args, {
    cwd: backendDir,
    env,
    stdio: ['ignore', 'pipe', 'pipe'],
  });

  const logFile = path.join(app.getPath('logs'), 'backend.log');
  const logStream = fs.createWriteStream(logFile, { flags: 'a' });

  backendProc.stdout.on('data', d => {
    const msg = d.toString().trim();
    console.log('[Backend]', msg);
    logStream.write(msg + '\n');
    if (msg.includes('Application startup complete')) backendReady = true;
  });

  backendProc.stderr.on('data', d => {
    const msg = d.toString().trim();
    console.error('[Backend ERR]', msg);
    logStream.write('[ERR] ' + msg + '\n');
    // Check for missing deps
    if (msg.includes('ModuleNotFoundError') || msg.includes('No module named')) {
      setSplashStatus('Cài đặt dependencies Python...');
      installDeps(python, port);
    }
  });

  backendProc.on('exit', (code, signal) => {
    console.log(`[Backend] exited code=${code} signal=${signal}`);
    if (code !== 0 && mainWindow && !mainWindow.isDestroyed()) {
      dialog.showErrorBox('Backend crashed',
        `Python backend đã dừng (code ${code}).\nXem log: ${logFile}`);
    }
  });
}

function installDeps(python, port) {
  const reqFile = path.join(rootDir, 'requirements.txt');
  if (!fs.existsSync(reqFile)) return;
  console.log('[Deps] Installing requirements...');
  const pip = spawn(python, ['-m', 'pip', 'install', '-r', reqFile, '--break-system-packages', '-q'], {
    cwd: rootDir, stdio: ['ignore','pipe','pipe']
  });
  pip.on('exit', code => {
    console.log(`[Deps] pip exit ${code}`);
    if (code === 0) {
      // Re-spawn backend
      if (backendProc) try { backendProc.kill(); } catch {}
      spawnBackend(port);
    }
  });
}

// ── IPC handlers ──────────────────────────────────────────────────────────────
ipcMain.handle('get-app-info', () => ({
  version: app.getVersion(),
  port: backendPort,
  userData: app.getPath('userData'),
  logs: app.getPath('logs'),
  platform: process.platform,
}));

ipcMain.handle('show-save-dialog', async (_, opts) => {
  const result = await dialog.showSaveDialog(mainWindow, opts);
  return result;
});

ipcMain.handle('show-open-dialog', async (_, opts) => {
  const result = await dialog.showOpenDialog(mainWindow, opts);
  return result;
});

ipcMain.handle('write-file', async (_, { filePath, data, encoding }) => {
  fs.writeFileSync(filePath, Buffer.from(data), encoding || 'binary');
  return true;
});

ipcMain.handle('open-path', (_, p) => shell.openPath(p));
ipcMain.handle('open-external', (_, url) => shell.openExternal(url));

// ── App lifecycle ─────────────────────────────────────────────────────────────
app.whenReady().then(async () => {
  // Create log directory
  const logDir = app.getPath('logs');
  if (!fs.existsSync(logDir)) fs.mkdirSync(logDir, { recursive: true });

  createSplash();
  setSplashStatus('Đang tìm port...');

  try {
    backendPort = await findFreePort(BACKEND_PORT_START);
    setSplashStatus(`Khởi động backend (port ${backendPort})...`);
    spawnBackend(backendPort);

    setSplashStatus('Chờ backend sẵn sàng...');
    await waitForBackend(backendPort, SPLASH_TIMEOUT_MS);

    setSplashStatus('Mở ứng dụng...');
    createMainWindow(backendPort);

  } catch(e) {
    console.error('Startup error:', e);
    if (splashWin) splashWin.close();
    dialog.showErrorBox('Lỗi khởi động', `Không thể khởi động backend:\n${e.message}\n\nVui lòng kiểm tra Python và requirements.txt`);
    app.quit();
  }
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});

app.on('activate', () => {
  if (!mainWindow) createMainWindow(backendPort);
});

app.on('before-quit', () => {
  if (backendProc) {
    console.log('[Backend] Terminating...');
    try {
      if (process.platform === 'win32') {
        spawn('taskkill', ['/pid', backendProc.pid.toString(), '/f', '/t']);
      } else {
        backendProc.kill('SIGTERM');
      }
    } catch(e) { console.error('Kill error:', e); }
  }
});

// Prevent multiple instances
const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });
}
