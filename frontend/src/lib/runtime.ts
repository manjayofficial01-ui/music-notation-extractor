/**
 * True when the frontend is built for the hosted Vercel serverless deployment
 * (`vite build --mode web`), or explicitly enabled via VITE_WEB_SERVERLESS=1.
 *
 * Local `npm run dev` / `npm run build` and desktop Electron builds use the
 * stateful local FastAPI job server (`api.ts` direct HTTP calls) and are
 * completely unaffected.
 */
export const IS_WEB_SERVERLESS: boolean =
  import.meta.env.MODE === 'web' ||
  import.meta.env.MODE === 'anna' ||
  import.meta.env.VITE_WEB_SERVERLESS === '1'

/**
 * True when the frontend is built for the Anna OS app (`vite build --mode anna`).
 *
 * The Anna bundle runs in a sandboxed iframe on anna.partners and computes on
 * the same stateless hosted engine as the web build (so `IS_WEB_SERVERLESS` is
 * implied), but persists durable job state in Anna's APS storage and exports
 * through Anna chat artifacts instead of sandboxed browser downloads.
 */
export const IS_ANNA: boolean = import.meta.env.MODE === 'anna'

/** The stateless compute backend every hosted build talks to (Anna iframes have no same-origin /api). */
export const HOSTED_API_BASE: string =
  (import.meta.env.VITE_API_BASE as string | undefined) ||
  (IS_ANNA ? 'https://music-notation-extractor.vercel.app' : '')

/**
 * The Anna bundle is served from a versioned subpath
 * (/anna-apps/{slug}/{version}/), so root-absolute asset URLs would 404 there.
 * All static runtime assets (icon, SoundFont, AudioWorklet) resolve through this base.
 */
export const ASSET_BASE: string = IS_ANNA ? './' : '/'
export const APP_ICON_SRC: string = `${ASSET_BASE}icon.svg`
export const APP_VERSION: string = typeof __APP_VERSION__ !== 'undefined' ? __APP_VERSION__ : '0.0.0'
export const DEFAULT_SOUNDFONT_CHUNKS: number = IS_ANNA ? 4 : 0
