/**
 * Loads the libvorbis WebAssembly module used by the in-browser Ogg encoder
 * (`webAudioPrepare.ts`). Vite bundles the module as a URL asset, so it is
 * fetched once and handed to `createEncoder` as bytes.
 *
 * wasm-media-encoders is MIT licensed (see the web-mode fine print).
 */
export async function loadOggWasm(): Promise<ArrayBuffer> {
  const { default: wasmUrl } = await import('wasm-media-encoders/wasm/ogg.wasm?url')
  const response = await fetch(wasmUrl)
  if (!response.ok) throw new Error(`The Ogg Vorbis encoder could not be loaded (${response.status}).`)
  return response.arrayBuffer()
}
