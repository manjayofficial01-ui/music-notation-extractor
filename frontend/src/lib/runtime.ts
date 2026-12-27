/**
 * True when the frontend is built for the hosted Vercel serverless deployment
 * (`vite build --mode web`), or explicitly enabled via VITE_WEB_SERVERLESS=1.
 *
 * Local `npm run dev` / `npm run build` and desktop Electron builds use the
 * stateful local FastAPI job server (`api.ts` direct HTTP calls) and are
 * completely unaffected.
 */
export const IS_WEB_SERVERLESS: boolean =
  import.meta.env.MODE === 'web' || import.meta.env.VITE_WEB_SERVERLESS === '1'
