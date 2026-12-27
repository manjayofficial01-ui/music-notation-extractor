'use strict'

// Build the standalone backend runtime (PyInstaller onedir) used by the
// packaged Electron app. Requires PyInstaller in the project Python.
//
// Usage (from desktop/):  node scripts/build-backend.cjs   (or: npm run build:backend)

const { spawnSync } = require('node:child_process')
const fs = require('node:fs')
const path = require('node:path')

const DESKTOP_DIR = path.resolve(__dirname, '..')
const REPO_ROOT = path.resolve(DESKTOP_DIR, '..')
const SPEC = path.join(DESKTOP_DIR, 'backend.spec')
const DIST_DIR = path.join(DESKTOP_DIR, 'backend-dist')
const WORK_DIR = path.join(DESKTOP_DIR, 'build', 'pyinstaller')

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

const python = findPython()
const check = spawnSync(python, ['-m', 'PyInstaller', '--version'], { cwd: DESKTOP_DIR, encoding: 'utf8' })
if (check.status !== 0) {
  console.error('PyInstaller is not installed for this Python:', python)
  console.error('Install it with: uv pip install --python .venv/Scripts/python.exe pyinstaller')
  process.exit(1)
}
console.log(`Using Python: ${python} (PyInstaller ${String(check.stdout || '').trim()})`)

const result = spawnSync(
  python,
  ['-m', 'PyInstaller', '--noconfirm', '--clean', '--distpath', DIST_DIR, '--workpath', WORK_DIR, SPEC],
  { cwd: DESKTOP_DIR, stdio: 'inherit' },
)
if (result.error) {
  console.error('Failed to start PyInstaller:', result.error.message)
  process.exit(1)
}
if (result.status !== 0) {
  console.error(`PyInstaller failed with exit code ${result.status}`)
  process.exit(result.status || 1)
}

const exeName = process.platform === 'win32' ? 'music-notation-extractor-backend.exe' : 'music-notation-extractor-backend'
const output = path.join(DIST_DIR, 'music-notation-extractor-backend', exeName)
if (!fs.existsSync(output)) {
  console.error('PyInstaller finished but the backend runtime was not found:', output)
  process.exit(1)
}
console.log(`Backend runtime ready: ${output}`)
