'use strict'

// music-notation-extractor desktop shell.
//
// Starts the local FastAPI backend (which also serves the built frontend) on a
// free 127.0.0.1 port, then opens it in a hardened BrowserWindow. The backend
// is stopped when the app quits. All job data stays in the per-user data folder
// unless SC_DATA_DIR overrides it.

const { app, BrowserWindow, Menu, dialog, session, shell } = require('electron')
const { spawn, spawnSync } = require('node:child_process')
const fs = require('node:fs')
const http = require('node:http')
const net = require('node:net')
const path = require('node:path')

const APP_ID = 'local.musicnotationextractor.desktop'
const APP_NAME = 'music-notation-extractor'
const IS_PLAYBACK_SMOKE = process.argv.includes('--playback-smoke')
const IS_SMOKE = process.argv.includes('--smoke-test') || IS_PLAYBACK_SMOKE
const OPEN_DEVTOOLS = process.argv.includes('--devtools')
const REPO_ROOT = path.resolve(__dirname, '..')
const HEALTH_TIMEOUT_MS = 120000

let mainWindow = null
let backendProc = null
let backendState = null
let backendPort = null
let appUrl = null
let paths = null
let quitting = false
let smokeDone = false

function log(...args) {
  console.log('[music-notation-extractor]', ...args)
}

function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

function resolvePaths() {
  const resourcesRoot = app.isPackaged ? process.resourcesPath : REPO_ROOT
  const dataDir = path.resolve(process.env.SC_DATA_DIR || path.join(app.getPath('userData'), 'data'))
  const logDir = path.join(dataDir, 'logs')
  fs.mkdirSync(logDir, { recursive: true })
  const frontendDist = process.env.SC_FRONTEND_DIST
    ? path.resolve(process.env.SC_FRONTEND_DIST)
    : app.isPackaged
      ? path.join(resourcesRoot, 'frontend', 'dist')
      : path.join(REPO_ROOT, 'frontend', 'dist')
  return { resourcesRoot, dataDir, logDir, frontendDist, backendLog: path.join(logDir, 'backend.log') }
}

function tailFile(file, maxChars = 4000) {
  try {
    const text = fs.readFileSync(file, 'utf8')
    return text.length > maxChars ? text.slice(-maxChars) : text
  } catch {
    return '(no backend log yet)'
  }
}

function findDevPython() {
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

function resolveBackendCommand() {
  if (app.isPackaged) {
    const exeName = process.platform === 'win32' ? 'music-notation-extractor-backend.exe' : 'music-notation-extractor-backend'
    const candidates = [
      path.join(process.resourcesPath, 'backend-runtime', exeName),
      path.join(process.resourcesPath, 'backend-runtime', 'music-notation-extractor-backend', exeName),
    ]
    const runtime = candidates.find((candidate) => fs.existsSync(candidate))
    if (runtime) return { command: runtime, args: [], cwd: path.dirname(runtime) }
    const devScript = path.join(REPO_ROOT, 'backend', 'serve.py')
    if (fs.existsSync(devScript)) {
      return { command: findDevPython(), args: [devScript], cwd: REPO_ROOT }
    }
    throw new Error(
      'The bundled backend runtime is missing from this package (resources/backend-runtime). ' +
        'Rebuild it with "npm run build:backend" before packaging.',
    )
  }
  const serveScript = path.join(REPO_ROOT, 'backend', 'serve.py')
  if (!fs.existsSync(serveScript)) {
    throw new Error(`Backend launcher not found: ${serveScript}`)
  }
  return { command: findDevPython(), args: [serveScript], cwd: REPO_ROOT }
}

function getFreePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer()
    server.unref()
    server.on('error', reject)
    server.listen(0, '127.0.0.1', () => {
      const address = server.address()
      const port = typeof address === 'object' && address ? address.port : null
      server.close(() => (port ? resolve(port) : reject(new Error('Could not allocate a local port.'))))
    })
  })
}

function httpGetJson(url, timeoutMs = 1500) {
  return new Promise((resolve, reject) => {
    const req = http.get(url, { timeout: timeoutMs }, (res) => {
      let body = ''
      res.setEncoding('utf8')
      res.on('data', (chunk) => {
        body += chunk
      })
      res.on('end', () => {
        if (res.statusCode !== 200) {
          reject(new Error(`HTTP ${res.statusCode}`))
          return
        }
        try {
          resolve(JSON.parse(body))
        } catch (err) {
          reject(err)
        }
      })
    })
    req.on('timeout', () => req.destroy(new Error('request timed out')))
    req.on('error', reject)
  })
}

function rotateBackendLogIfNeeded(logPath, maxBytes = 8 * 1024 * 1024) {
  try {
    if (!fs.existsSync(logPath)) return
    const stat = fs.statSync(logPath)
    if (stat.size < maxBytes) return
    const prev = logPath.endsWith('.log') ? `${logPath.slice(0, -4)}.prev.log` : `${logPath}.prev`
    if (fs.existsSync(prev)) fs.unlinkSync(prev)
    fs.renameSync(logPath, prev)
  } catch {
    // Best-effort log rotation must never prevent backend startup.
  }
}

function resolveOptionalDocPath(name, packagedSubpath) {
  const candidates = app.isPackaged
    ? [path.join(process.resourcesPath, name), packagedSubpath && path.join(process.resourcesPath, packagedSubpath)].filter(Boolean)
    : [path.join(REPO_ROOT, name), path.join(REPO_ROOT, 'frontend', 'dist', name)].filter(Boolean)
  return candidates.find((p) => fs.existsSync(p)) || null
}

async function startBackend() {
  const { command, args, cwd } = resolveBackendCommand()
  const port = await getFreePort()
  backendPort = port
  appUrl = `http://127.0.0.1:${port}`

  rotateBackendLogIfNeeded(paths.backendLog)
  const logStream = fs.createWriteStream(paths.backendLog, { flags: 'a' })
  logStream.write(`\n--- music-notation-extractor backend start ${new Date().toISOString()} ---\n`)
  logStream.write(`command: ${command} ${args.join(' ')}\n`)
  logStream.write(`data: ${paths.dataDir}\nfrontend: ${paths.frontendDist}\nport: ${port}\n`)

  const env = {
    ...process.env,
    PYTHONUNBUFFERED: '1',
    PYTHONIOENCODING: 'utf-8',
    SC_DESKTOP: '1',
    SC_HOST: '127.0.0.1',
    SC_PORT: String(port),
    SC_DATA_DIR: paths.dataDir,
    SC_FRONTEND_DIST: paths.frontendDist,
    SC_LOG_LEVEL: process.env.SC_LOG_LEVEL || 'warning',
  }
  if (!process.env.SC_FFMPEG) delete env.SC_FFMPEG
  if (!process.env.SC_PIANO_CHECKPOINT && app.isPackaged) {
    const bundledCkpt = path.join(process.resourcesPath, 'models', 'note_F1=0.9677_pedal_F1=0.9186.pth')
    if (fs.existsSync(bundledCkpt)) env.SC_PIANO_CHECKPOINT = bundledCkpt
  }

  const state = { exited: false, code: null, signal: null, error: null }
  backendState = state
  log('starting backend:', command, args.join(' '), 'port', port)
  const child = spawn(command, args, { cwd, env, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] })
  backendProc = child
  state.child = child

  let logBuffer = ''
  const pump = (chunk) => {
    logBuffer += chunk.toString()
    let idx
    while ((idx = logBuffer.indexOf('\n')) >= 0) {
      const line = logBuffer.slice(0, idx)
      logStream.write(`${line}\n`)
      if (IS_SMOKE || OPEN_DEVTOOLS) console.log(`[backend] ${line}`)
      logBuffer = logBuffer.slice(idx + 1)
    }
  }
  child.stdout.on('data', pump)
  child.stderr.on('data', pump)

  child.on('error', (err) => {
    state.error = err
    state.exited = true
    logStream.write(`spawn error: ${err.message}\n`)
  })
  child.on('exit', (code, signal) => {
    if (logBuffer) logStream.write(`${logBuffer}\n`)
    logBuffer = ''
    logStream.write(`backend exited code=${code} signal=${signal}\n`)
    logStream.end()
    state.exited = true
    state.code = code
    state.signal = signal
    if (backendProc === child) backendProc = null
    if (!quitting && !smokeDone && state.ready) {
      const detail = `The local analysis engine stopped unexpectedly (exit code ${code ?? signal}).\n\n${tailFile(paths.backendLog, 1500)}`
      dialog.showMessageBox({ type: 'error', title: `${APP_NAME} engine stopped`, message: 'The analysis engine stopped unexpectedly.', detail }).catch(() => {})
      app.quit()
    }
  })

  const started = Date.now()
  let lastError = ''
  while (Date.now() - started < HEALTH_TIMEOUT_MS) {
    if (quitting) throw new Error('Startup cancelled.')
    if (state.error) {
      throw new Error(
        `Could not start the local Python engine (${command}): ${state.error.message}\n\n` +
          'Run "npm install" inside frontend/ and create the .venv as described in README.md, or set SC_PYTHON to a Python with the engine dependencies.\n\n' +
          tailFile(paths.backendLog, 2000),
      )
    }
    if (state.exited) {
      throw new Error(
        `The local engine exited before it was ready (exit code ${state.code ?? state.signal}).\n\n${tailFile(paths.backendLog, 3000)}`,
      )
    }
    try {
      const health = await httpGetJson(`${appUrl}/api/health`)
      state.ready = true
      log('backend ready:', JSON.stringify({ engine: health.engine_version, port }))
      return health
    } catch (err) {
      lastError = err instanceof Error ? err.message : String(err)
      await delay(250)
    }
  }
  throw new Error(
    `The local engine was not ready after ${Math.round(HEALTH_TIMEOUT_MS / 1000)} s (${lastError}).\n\n${tailFile(paths.backendLog, 3000)}`,
  )
}

function stopBackend() {
  const child = backendProc
  backendProc = null
  if (!child || child.exitCode !== null || child.killed) return
  const pid = child.pid
  if (!pid) return
  if (process.platform === 'win32') {
    spawnSync('taskkill', ['/PID', String(pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' })
  } else {
    try {
      child.kill('SIGTERM')
    } catch {
      // already gone
    }
  }
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 1000,
    minWidth: 1024,
    minHeight: 700,
    show: false,
    backgroundColor: '#f4f0e7',
    title: `${APP_NAME} v${app.getVersion()}`,
    icon: path.join(__dirname, 'assets', 'icon.png'),
    autoHideMenuBar: false,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      spellcheck: false,
      // music-notation-extractor is a local music player/editor: allow score audio preview and
      // metronome playback without browser tab autoplay friction.
      autoplayPolicy: 'no-user-gesture-required',
    },
  })
  mainWindow.once('ready-to-show', () => {
    if (mainWindow) mainWindow.show()
  })
  mainWindow.on('closed', () => {
    mainWindow = null
  })
  mainWindow.loadFile(path.join(__dirname, 'loading.html'))

  const allowedOrigin = () => appUrl
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//i.test(url) && !url.startsWith(allowedOrigin())) {
      void shell.openExternal(url)
    }
    return { action: 'deny' }
  })
  mainWindow.webContents.on('will-navigate', (event, url) => {
    if (url.startsWith(allowedOrigin())) return
    if (url.startsWith('file://') && url.endsWith('/loading.html')) return
    event.preventDefault()
    if (/^https?:\/\//i.test(url)) void shell.openExternal(url)
  })
}

function setupSession() {
  session.defaultSession.setPermissionRequestHandler((_webContents, _permission, callback) => callback(false))
  session.defaultSession.setPermissionCheckHandler(() => false)
}

function showAbout() {
  void dialog.showMessageBox({
    type: 'info',
    title: `About ${APP_NAME}`,
    message: `${APP_NAME} ${app.getVersion()}`,
    detail:
      'Turn a solo-piano recording into a score you can check, correct and export.\n\n' +
      'Score playback uses natural SoundFont 2 instruments (GeneralUser GS by S. Christian Collins, or your own SF2) with human phrasing, sustain pedaling and stereo room reverb.\n\n' +
      'Processing runs locally on this computer. Accuracy is validated on controlled synthetic fixtures only; real recordings, mixed songs and note-offset timing are not yet validated.\n\n' +
      `Electron ${process.versions.electron} · Chromium ${process.versions.chrome} · Node ${process.versions.node}`,
    buttons: ['OK'],
  })
}

async function openDocFile(filePath, label) {
  if (!filePath) {
    await dialog.showMessageBox({ type: 'info', message: `${label} is not available in this build.` })
    return
  }
  const err = await shell.openPath(filePath)
  if (err) {
    await dialog.showMessageBox({ type: 'warning', message: `Could not open ${label}: ${err}`, detail: filePath })
  }
}

function buildMenu() {
  const isDev = !app.isPackaged
  const template = [
    {
      label: 'File',
      submenu: [
        { label: 'Open data folder', click: () => void shell.openPath(paths.dataDir) },
        { label: 'Open logs folder', click: () => void shell.openPath(paths.logDir) },
        { type: 'separator' },
        { label: 'Quit music-notation-extractor', accelerator: 'CmdOrCtrl+Q', click: () => app.quit() },
      ],
    },
    {
      label: 'Edit',
      submenu: [
        { role: 'cut' },
        { role: 'copy' },
        { role: 'paste' },
        { role: 'selectAll' },
      ],
    },
    {
      label: 'View',
      submenu: [
        { role: 'reload' },
        ...(isDev || OPEN_DEVTOOLS ? [{ role: 'toggleDevTools' }] : []),
        { type: 'separator' },
        { role: 'resetZoom' },
        { role: 'zoomIn' },
        { role: 'zoomOut' },
        { type: 'separator' },
        { role: 'togglefullscreen' },
      ],
    },
    {
      label: 'Help',
      submenu: [
        { label: 'About music-notation-extractor', click: showAbout },
        { type: 'separator' },
        {
          label: 'Third-Party Notices & Licenses',
          click: () => void openDocFile(resolveOptionalDocPath('THIRD_PARTY_NOTICES.txt'), 'THIRD_PARTY_NOTICES.txt'),
        },
        {
          label: 'SoundFont License (GeneralUser GS)',
          click: () =>
            void openDocFile(
              paths && paths.frontendDist
                ? path.join(paths.frontendDist, 'soundfonts', 'LICENSE-GeneralUser-GS.txt')
                : null,
              'GeneralUser GS License',
            ),
        },
      ],
    },
  ]
  Menu.setApplicationMenu(Menu.buildFromTemplate(template))
}

async function runSmokeTest() {
  const fixture = process.env.SC_SMOKE_FIXTURE
  const result = { port: backendPort, dataDir: paths.dataDir, fixtureRun: null }

  let ui = null
  for (let i = 0; i < 60; i += 1) {
    ui = await mainWindow.webContents.executeJavaScript(`(() => {
      const root = document.getElementById('root');
      const healthEl = document.querySelector('.topbar');
      const uploadEl = document.querySelector('.upload-paper');
      const brandIcon = document.querySelector('.topbar img.brand-mark');
      return {
        href: location.href,
        rendered: Boolean(root && root.children.length && healthEl && uploadEl),
        heading: (document.querySelector('h1')?.textContent || '').trim(),
        title: document.title,
        isolated: typeof window.require === 'undefined' && typeof window.process === 'undefined',
        iconLoaded: Boolean(brandIcon && brandIcon.complete && brandIcon.naturalWidth > 0),
        favicon: document.querySelector('link[rel="icon"][href="/icon.svg"]')?.getAttribute('href') || null
      };
    })()`)
    if (ui && ui.rendered) break
    await delay(250)
  }
  if (!ui || !ui.rendered) throw new Error(`UI did not render: ${JSON.stringify(ui)}`)
  if (!ui.isolated) throw new Error('Renderer is not isolated from Node.js.')
  result.ui = ui

  result.securityHeaders = await new Promise((resolve, reject) => {
    const req = http.get(`${appUrl}/`, (res) => {
      res.resume()
      res.on('end', () => {
        resolve({
          status: res.statusCode,
          csp: String(res.headers['content-security-policy'] || ''),
          nosniff: String(res.headers['x-content-type-options'] || ''),
        })
      })
    })
    req.on('error', reject)
  })
  if (!result.securityHeaders.csp.includes("default-src 'self'") || result.securityHeaders.nosniff !== 'nosniff') {
    throw new Error(`Security headers missing: ${JSON.stringify(result.securityHeaders)}`)
  }

  result.hostHeaderGuard = await new Promise((resolve, reject) => {
    const req = http.get(
      { hostname: '127.0.0.1', port: backendPort, path: '/api/health', headers: { Host: 'evil.rebinding.invalid' } },
      (res) => {
        res.resume()
        res.on('end', () => resolve({ status: res.statusCode }))
      },
    )
    req.on('error', reject)
  })
  if (result.hostHeaderGuard.status !== 400) {
    throw new Error(`DNS rebinding Host header was not rejected (got ${result.hostHeaderGuard.status})`)
  }

  if (IS_PLAYBACK_SMOKE) {
    result.playback = await mainWindow.webContents.executeJavaScript(
      `(async () => {
        const out = {};
        // 1. Worklet bundle served and reachable.
        const wlRes = await fetch('/worklets/score-playback-worklet.js');
        if (!wlRes.ok) throw new Error('Worklet fetch failed: HTTP ' + wlRes.status);
        out.workletBytes = (await wlRes.arrayBuffer()).byteLength;
        out.workletType = wlRes.headers.get('content-type');

        // 2. SoundFont served with full expected size and binary type.
        const sfRes = await fetch('/soundfonts/GeneralUser-GS.sf2');
        if (!sfRes.ok) throw new Error('SoundFont fetch failed: HTTP ' + sfRes.status);
        out.sfType = sfRes.headers.get('content-type');
        const sfBuf = await sfRes.arrayBuffer();
        out.sfBytes = sfBuf.byteLength;
        if (out.sfBytes < 30000000) throw new Error('SoundFont smaller than expected: ' + out.sfBytes);

        // 3. Real AudioWorklet + SpessaSynth PCM synthesis in Chromium.
        const ctx = new AudioContext({ sampleRate: 48000 });
        await ctx.resume();
        await ctx.audioWorklet.addModule('/worklets/score-playback-worklet.js');
        const node = new AudioWorkletNode(ctx, 'score-scribe-sf2', {
          numberOfInputs: 0, numberOfOutputs: 1, outputChannelCount: [2],
        });
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 2048;
        const silentGain = ctx.createGain();
        silentGain.gain.value = 0;
        node.connect(analyser);
        analyser.connect(silentGain);
        silentGain.connect(ctx.destination);

        node.onprocessorerror = (e) => console.error('WORKLET PROCESSOR ERROR', String(e));
        const bankInfo = await new Promise((resolve, reject) => {
          const timer = setTimeout(() => reject(new Error('bankLoaded timeout (last msg: ' + JSON.stringify(lastMsg) + ')')), 20000);
          let lastMsg = null;
          node.port.onmessage = (ev) => {
            lastMsg = ev.data && ev.data.type !== 'noteActivity' ? ev.data : { type: 'noteActivity' };
            if (ev.data && ev.data.type === 'bankLoaded') {
              clearTimeout(timer);
              resolve(ev.data);
            } else if (ev.data && ev.data.type === 'error') {
              clearTimeout(timer);
              reject(new Error('Worklet error: ' + ev.data.message));
            }
          };
          const copy = sfBuf.slice(0);
          node.port.postMessage({ type: 'loadBank', buffer: copy }, [copy]);
        });
        out.presets = bankInfo.presets;

        node.port.postMessage({ type: 'setupChannels', setup: [
          { channel: 0, program: 0, volume: 105, pan: 64, reverbSend: 70, chorusSend: 10, expression: 100 },
        ] });
        const now = ctx.currentTime;
        node.port.postMessage({ type: 'schedule', events: [
          { time: now + 0.02, order: 3, seq: 1, kind: 'noteOn', channel: 0, a: 60, b: 100, pitch: 60 },
          { time: now + 0.03, order: 3, seq: 2, kind: 'noteOn', channel: 0, a: 64, b: 92, pitch: 64 },
          { time: now + 0.04, order: 3, seq: 3, kind: 'noteOn', channel: 0, a: 67, b: 92, pitch: 67 },
          { time: now + 0.6, order: 2, seq: 4, kind: 'noteOff', channel: 0, a: 60, b: 0, pitch: 60 },
          { time: now + 0.61, order: 2, seq: 5, kind: 'noteOff', channel: 0, a: 64, b: 0, pitch: 64 },
          { time: now + 0.62, order: 2, seq: 6, kind: 'noteOff', channel: 0, a: 67, b: 0, pitch: 67 },
        ] });
        await new Promise((r) => setTimeout(r, 260));
        const data = new Float32Array(analyser.fftSize);
        analyser.getFloatTimeDomainData(data);
        let peak = 0;
        for (let i = 0; i < data.length; i++) peak = Math.max(peak, Math.abs(data[i]));
        out.livePeak = peak;

        // 4. Queue-clearing guarantee: schedule a loud future note, clear immediately,
        //    then verify silence afterwards (no ghost notes).
        const tGhost = ctx.currentTime + 0.06;
        node.port.postMessage({ type: 'schedule', events: [
          { time: tGhost, order: 3, seq: 10, kind: 'noteOn', channel: 0, a: 96, b: 127, pitch: 96 },
        ] });
        node.port.postMessage({ type: 'clear', mode: 'hard' });
        await new Promise((r) => setTimeout(r, 320));
        analyser.getFloatTimeDomainData(data);
        let ghostPeak = 0;
        for (let i = 0; i < data.length; i++) ghostPeak = Math.max(ghostPeak, Math.abs(data[i]));
        out.ghostPeak = ghostPeak;

        node.disconnect();
        await ctx.close();
        if (!(out.livePeak > 0.001)) throw new Error('Live AudioWorklet output was silent (peak=' + out.livePeak + ')');
        if (out.ghostPeak > 0.0002) throw new Error('Ghost note sounded after queue clear (peak=' + out.ghostPeak + ')');
        return out;
      })()`,
    )

    // 5. Path traversal containment check against the SPA handler.
    const traversalProbe = await new Promise((resolve) => {
      const req = http.get(`${appUrl}/..%2f..%2f..%2fbackend%2fapp%2fmain.py`, (res) => {
        let body = '';
        res.setEncoding('utf8');
        res.on('data', (c) => { body += c; });
        res.on('end', () => resolve({ status: res.statusCode, leaked: body.includes('from sc_engine import') }));
      });
      req.on('error', () => resolve({ status: 0, leaked: false }));
    });
    if (traversalProbe.leaked) throw new Error('SPA path traversal leaked backend source file');
    result.traversalGuard = traversalProbe;
  }

  result.health = await mainWindow.webContents.executeJavaScript(
    `fetch('/api/health').then((r) => r.json()).then((h) => ({ status: h.status, engine: h.engine_version, basic_pitch: h.backends.basic_pitch.available, swift_f0: h.backends.swift_f0 ? h.backends.swift_f0.available : null }))`,
  )
  result.jobsBefore = await mainWindow.webContents.executeJavaScript(`fetch('/api/jobs').then((r) => r.json()).then((d) => d.jobs.length)`)

  if (fixture) {
    if (!fs.existsSync(fixture)) throw new Error(`SC_SMOKE_FIXTURE not found: ${fixture}`)
    const form = new FormData()
    form.append('file', new Blob([fs.readFileSync(fixture)], { type: 'audio/wav' }), path.basename(fixture))
    form.append('mode', 'solo_piano')
    const created = await fetch(`${appUrl}/api/jobs`, { method: 'POST', body: form })
    if (!created.ok) throw new Error(`Upload failed: HTTP ${created.status} ${await created.text()}`)
    const job = await created.json()
    let finalJob = job
    const deadline = Date.now() + 120000
    while (Date.now() < deadline) {
      await delay(500)
      const res = await fetch(`${appUrl}/api/jobs/${job.id}`)
      finalJob = await res.json()
      if (['done', 'error', 'cancelled'].includes(finalJob.status)) break
    }
    if (finalJob.status !== 'done') throw new Error(`Job did not finish: ${finalJob.status} ${finalJob.error || ''}`)
    const xmlRes = await fetch(`${appUrl}/api/jobs/${job.id}/files/musicxml`)
    const xml = await xmlRes.text()
    if (!xmlRes.ok || !xml.includes('<score-partwise')) throw new Error('MusicXML export missing from finished job.')
    const del = await fetch(`${appUrl}/api/jobs/${job.id}`, { method: 'DELETE' })
    result.fixtureRun = {
      status: finalJob.status,
      runtimeSec: finalJob.runtime_sec,
      measures: finalJob.report?.notation?.measures,
      exported: Object.values(finalJob.report?.exports || {}).every((v) => v.ok),
      deleted: del.ok,
    }
  }

  console.log(`SMOKE_OK ${JSON.stringify(result)}`)
}

async function start() {
  app.setName(APP_NAME)
  app.setAppUserModelId(APP_ID)
  paths = resolvePaths()
  setupSession()
  buildMenu()
  createWindow()

  try {
    await startBackend()
    if (quitting || !mainWindow) return
    await mainWindow.loadURL(appUrl)
    if (OPEN_DEVTOOLS) mainWindow.webContents.openDevTools({ mode: 'detach' })
    if (IS_SMOKE) {
      try {
        await runSmokeTest()
        smokeDone = true
        stopBackend()
        app.exit(0)
      } catch (err) {
        console.error('SMOKE_FAIL', err instanceof Error ? err.stack || err.message : String(err))
        smokeDone = true
        stopBackend()
        app.exit(1)
      }
    }
  } catch (err) {
    if (IS_SMOKE) {
      console.error('SMOKE_FAIL', err instanceof Error ? err.stack || err.message : String(err))
      smokeDone = true
      stopBackend()
      app.exit(1)
      return
    }
    const message = err instanceof Error ? err.message : String(err)
    console.error('[music-notation-extractor] startup failed:', message)
    if (quitting) return
    dialog.showErrorBox(`${APP_NAME} could not start`, message)
    app.quit()
  }
}

const gotLock = app.requestSingleInstanceLock()
if (!gotLock) {
  app.quit()
} else {
  app.on('second-instance', () => {
    if (!mainWindow) return
    if (mainWindow.isMinimized()) mainWindow.restore()
    mainWindow.focus()
  })

  app.whenReady().then(start)

  app.on('before-quit', () => {
    quitting = true
  })
  app.on('will-quit', () => {
    stopBackend()
  })
  app.on('window-all-closed', () => {
    app.quit()
  })
  process.on('exit', () => {
    stopBackend()
  })
}
