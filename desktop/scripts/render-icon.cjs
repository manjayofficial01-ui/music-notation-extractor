'use strict'

// Render the master SVG icon with Chromium (via Electron), then run the Pillow
// helper that writes the PNG/ICO derivatives used by the desktop and web apps.
//
// Usage (from desktop/):  ./node_modules/.bin/electron scripts/render-icon.cjs
// or:                     npm run icons

const { app, BrowserWindow } = require('electron')
const { spawnSync } = require('node:child_process')
const fs = require('node:fs')
const path = require('node:path')

const DESKTOP_DIR = path.resolve(__dirname, '..')
const REPO_ROOT = path.resolve(DESKTOP_DIR, '..')
const SVG_PATH = path.join(DESKTOP_DIR, 'assets', 'icon.svg')
const BUILD_DIR = path.join(DESKTOP_DIR, 'build')
const MASTER_PNG = path.join(BUILD_DIR, 'icon-master.png')
const SIZE = 512 // Offscreen windows larger than the display work area are clamped on Windows.

function findPython() {
  const candidates = [
    process.env.SC_PYTHON,
    process.platform === 'win32' ? path.join(REPO_ROOT, '.venv', 'Scripts', 'python.exe') : path.join(REPO_ROOT, '.venv', 'bin', 'python'),
    process.platform === 'win32' ? 'python.exe' : 'python3',
  ].filter(Boolean)
  for (const candidate of candidates) {
    if (!path.isAbsolute(candidate) || fs.existsSync(candidate)) return candidate
  }
  return 'python'
}

app.commandLine.appendSwitch('disable-gpu')

app.whenReady().then(async () => {
  try {
    fs.mkdirSync(BUILD_DIR, { recursive: true })
    const svg = fs.readFileSync(SVG_PATH, 'utf8')
    const html = `<!doctype html><html><head><meta charset="utf-8"><style>html,body{margin:0;padding:0;background:transparent;overflow:hidden}svg{display:block;width:${SIZE}px;height:${SIZE}px}</style></head><body>${svg}</body></html>`
    const win = new BrowserWindow({
      width: SIZE,
      height: SIZE,
      useContentSize: true,
      show: false,
      frame: false,
      transparent: true,
      backgroundColor: '#00000000',
      webPreferences: { offscreen: true },
    })
    await win.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(html)}`)
    await new Promise((resolve) => setTimeout(resolve, 500))
    const image = await win.webContents.capturePage({ x: 0, y: 0, width: SIZE, height: SIZE })
    const png = image.toPNG()
    if (!png || png.length < 1000) throw new Error('Icon capture returned an empty image.')
    fs.writeFileSync(MASTER_PNG, png)
    console.log(`rendered ${MASTER_PNG} (${png.length} bytes)`)

    const helper = path.join(__dirname, 'make-icon-sizes.py')
    const result = spawnSync(findPython(), [helper, MASTER_PNG], { cwd: REPO_ROOT, stdio: 'inherit' })
    if (result.error) throw result.error
    if (result.status !== 0) throw new Error(`make-icon-sizes.py exited with code ${result.status}`)
    app.exit(0)
  } catch (err) {
    console.error('ICON_BUILD_FAIL', err instanceof Error ? err.stack || err.message : String(err))
    app.exit(1)
  }
})
