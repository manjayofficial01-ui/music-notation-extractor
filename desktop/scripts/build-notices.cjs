'use strict'

// Wrapper so `npm run build:notices` in desktop/ regenerates ../THIRD_PARTY_NOTICES.txt
// using the project virtualenv's Python metadata and the actual FFmpeg binary.
const { spawnSync } = require('node:child_process')
const path = require('node:path')
const fs = require('node:fs')

const root = path.resolve(__dirname, '..', '..')
const py = process.platform === 'win32'
  ? path.join(root, '.venv', 'Scripts', 'python.exe')
  : path.join(root, '.venv', 'bin', 'python')
const script = path.join(root, 'scripts', 'build_notices.py')

const exe = fs.existsSync(py) ? py : 'python'
const res = spawnSync(exe, [script], { stdio: 'inherit', cwd: root })
process.exit(res.status === null ? 1 : res.status)
