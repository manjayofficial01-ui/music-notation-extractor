/**
 * Reads an audio file's native sample rate from its container header.
 *
 * The browser's `decodeAudioData` always converts to the sample rate of the
 * `BaseAudioContext` it is called on, so the hosted upload converter
 * (`webAudioPrepare.ts`) has to open that context at the file's own rate to get
 * the samples out untouched. The headers are read here instead of with Web Audio
 * because no Web Audio API exposes the rate before decoding.
 *
 * Covers the formats the hosted upload accepts: WAV, FLAC, Ogg (Vorbis / Opus),
 * MP3, MP4 / M4A / MOV and WebM / MKV. Returns null for anything unrecognised;
 * callers then fall back to a default context rate.
 */

export const MAX_CONTEXT_SAMPLE_RATE = 768000
export const MIN_CONTEXT_SAMPLE_RATE = 8000

interface Atom {
  type: string
  bodyStart: number
  bodyEnd: number
}

interface EbmlElement {
  id: number
  bodyStart: number
  bodyEnd: number
}

const ascii = (b: Uint8Array, offset: number, length: number): string => {
  let text = ''
  for (let i = 0; i < length && offset + i < b.length; i++) text += String.fromCharCode(b[offset + i])
  return text
}

// Addition keeps the value unsigned; the shift-OR form overflows into negative numbers.
const u32le = (b: Uint8Array, o: number): number => b[o] + (b[o + 1] << 8) + (b[o + 2] << 16) + b[o + 3] * 0x1000000
const u32be = (b: Uint8Array, o: number): number => b[o] * 0x1000000 + ((b[o + 1] << 16) | (b[o + 2] << 8) | b[o + 3])

/** Returns the sample rate when the header is well formed and plausible, null otherwise. */
export function nativeSampleRate(bytes: Uint8Array): number | null {
  if (bytes.length < 12) return null
  const head = ascii(bytes, 0, 4)
  let rate: number | null = null
  if (head === 'RIFF' || head === 'RIFX' || head === 'RF64') rate = riffRate(bytes, head !== 'RIFX')
  else if (head === 'fLaC') rate = flacRate(bytes)
  else if (head === 'OggS') rate = oggRate(bytes)
  else if (bytes[0] === 0x1a && bytes[1] === 0x45 && bytes[2] === 0xdf && bytes[3] === 0xa3) rate = matroskaRate(bytes)
  // An ISO base media file opens with a 4-byte atom size; the type follows it.
  else if (ISO_BMFF_TOP_LEVEL.has(ascii(bytes, 4, 4))) rate = isoBmffRate(bytes)
  else rate = mp3Rate(bytes)
  return rate !== null && Number.isInteger(rate) && rate > 0 && rate <= MAX_CONTEXT_SAMPLE_RATE ? rate : null
}

// ---- WAV / RF64 ----------------------------------------------------------------

function riffRate(b: Uint8Array, littleEndian: boolean): number | null {
  if (ascii(b, 8, 4) !== 'WAVE') return null
  const u32 = littleEndian ? u32le : u32be
  // Chunks are walked rather than read at a fixed offset: some writers put a
  // JUNK or LIST chunk before fmt.
  let offset = 12
  while (offset + 8 <= b.length) {
    const id = ascii(b, offset, 4)
    const size = u32(b, offset + 4)
    if (id === 'fmt ') {
      // audio_format(2) channels(2) sample_rate(4), from the start of the chunk body.
      return offset + 16 <= b.length ? u32(b, offset + 12) : null
    }
    // RF64 stores the real data size in ds64 and 0xFFFFFFFF here.
    if (size === 0xffffffff) return null
    offset += 8 + size + (size & 1)
  }
  return null
}

// ---- FLAC ----------------------------------------------------------------------

function flacRate(b: Uint8Array): number | null {
  // STREAMINFO is always the first metadata block: 4-byte header, then two
  // block sizes and two frame sizes (10 bytes) ahead of the 20-bit rate.
  if (b.length < 21 || (b[4] & 0x7f) !== 0) return null
  return (b[18] << 12) | (b[19] << 4) | (b[20] >> 4)
}

// ---- Ogg (Vorbis / Opus) --------------------------------------------------------

function oggRate(b: Uint8Array): number | null {
  // Page header (27 bytes) + segment table, then the identification packet.
  if (b.length < 27) return null
  const packet = 27 + b[26]
  if (b[packet] === 1 && ascii(b, packet + 1, 6) === 'vorbis') return u32le(b, packet + 12)
  if (ascii(b, packet, 8) === 'OpusHead') return u32le(b, packet + 12)
  return null
}

// ---- MP3 -----------------------------------------------------------------------

function mp3Rate(b: Uint8Array): number | null {
  let offset = 0
  if (ascii(b, 0, 3) === 'ID3' && b[3] !== 0xff && b[4] !== 0xff) {
    const size = ((b[6] & 0x7f) << 21) | ((b[7] & 0x7f) << 14) | ((b[8] & 0x7f) << 7) | (b[9] & 0x7f)
    offset = 10 + size + (b[5] & 0x10 ? 10 : 0)
  }
  // The first frame header follows any ID3v2 tag; a small scan absorbs padding
  // and stray junk without having to trust the tag size blindly.
  const end = Math.min(b.length - 4, offset + 65536)
  for (let i = offset; i <= end; i++) {
    if (b[i] !== 0xff || (b[i + 1] & 0xe0) !== 0xe0) continue
    const version = (b[i + 1] >> 3) & 3
    const layer = (b[i + 1] >> 1) & 3
    const bitrateIndex = (b[i + 2] >> 4) & 0xf
    const rateIndex = (b[i + 2] >> 2) & 3
    if (version === 1 || layer === 0 || bitrateIndex === 15 || rateIndex === 3) continue
    const rates = version === 3 ? [44100, 48000, 32000] : version === 2 ? [22050, 24000, 16000] : [11025, 12000, 8000]
    return rates[rateIndex]
  }
  return null
}

// ---- MP4 / M4A / MOV (ISO base media file format) -------------------------------

const ISO_BMFF_TOP_LEVEL = new Set(['ftyp', 'moov', 'mdat', 'free', 'skip', 'wide', 'pnot', 'styp', 'sidx', 'moof'])
// Structural boxes only: media data (mdat) is opaque and meta carries a version prefix.
const ISO_BMFF_CONTAINERS = new Set(['moov', 'trak', 'mdia', 'minf', 'stbl', 'edts', 'udta', 'mvex', 'moof', 'traf'])

function* atoms(b: Uint8Array, start: number, end: number): Generator<Atom> {
  let offset = start
  while (offset + 8 <= end) {
    let size = u32be(b, offset)
    let header = 8
    if (size === 1) {
      // 64-bit size follows the type.
      if (offset + 16 > end) return
      size = u32be(b, offset + 8) * 4294967296 + u32be(b, offset + 12)
      header = 16
    } else if (size === 0) {
      // Extends to the end of the enclosing container.
      size = end - offset
    }
    if (size < header || offset + size > end) return
    yield { type: ascii(b, offset + 4, 4), bodyStart: offset + header, bodyEnd: offset + size }
    offset += size
  }
}

function findAtom(b: Uint8Array, start: number, end: number, type: string, depth = 0): Atom | null {
  for (const atom of atoms(b, start, end)) {
    if (atom.type === type) return atom
    if (depth < 6 && ISO_BMFF_CONTAINERS.has(atom.type)) {
      const hit = findAtom(b, atom.bodyStart, atom.bodyEnd, type, depth + 1)
      if (hit) return hit
    }
  }
  return null
}

function mdhdRate(b: Uint8Array, mdhd: Atom): number | null {
  // FullBox: version(1) flags(3), then 4- or 8-byte timestamps before the timescale.
  const offset = mdhd.bodyStart + (b[mdhd.bodyStart] === 1 ? 20 : 12)
  return offset + 4 <= mdhd.bodyEnd ? u32be(b, offset) : null
}

function isoBmffRate(b: Uint8Array): number | null {
  let tracks = 0
  let unlabelled: number | null = null
  for (const top of atoms(b, 0, b.length)) {
    if (top.type !== 'moov') continue
    for (const trak of atoms(b, top.bodyStart, top.bodyEnd)) {
      if (trak.type !== 'trak') continue
      tracks++
      const hdlr = findAtom(b, trak.bodyStart, trak.bodyEnd, 'hdlr')
      const mdhd = findAtom(b, trak.bodyStart, trak.bodyEnd, 'mdhd')
      const rate = mdhd ? mdhdRate(b, mdhd) : null
      if (rate === null) continue
      // hdlr: version/flags(4) pre_defined(4) handler_type(4).
      const handler = hdlr && hdlr.bodyStart + 12 <= hdlr.bodyEnd ? ascii(b, hdlr.bodyStart + 8, 4) : ''
      if (handler === 'soun') return rate
      if (!hdlr && unlabelled === null) unlabelled = rate
    }
  }
  return tracks === 1 ? unlabelled : null
}

// ---- WebM / MKV (Matroska) -------------------------------------------------------

const EBML_ID = 0x1a45dfa3
const SEGMENT_ID = 0x18538067
const TRACKS_ID = 0x1654ae6b
const TRACK_ENTRY_ID = 0xae
const TRACK_TYPE_ID = 0x83
const AUDIO_ID = 0xe1
const SAMPLING_FREQUENCY_ID = 0xb5

function readVint(b: Uint8Array, offset: number, keepMarker: boolean): { value: number; length: number } | null {
  if (offset >= b.length) return null
  const first = b[offset]
  let length = 1
  while (length <= 8 && (first & (0x80 >> (length - 1))) === 0) length++
  if (length > 8 || offset + length > b.length) return null
  // IDs keep the marker bit; sizes drop it. An all-ones size means "unknown".
  let value = keepMarker ? first : first & (0xff >> length)
  for (let i = 1; i < length; i++) value = value * 256 + b[offset + i]
  return { value, length }
}

function* ebmlElements(b: Uint8Array, start: number, end: number): Generator<EbmlElement> {
  let offset = start
  while (offset < end) {
    const id = readVint(b, offset, true)
    const size = id && readVint(b, offset + id.length, false)
    if (!id || !size) return
    const bodyStart = offset + id.length + size.length
    const unknown = size.value === 2 ** (7 * size.length) - 1
    const bodyEnd = unknown ? end : Math.min(end, bodyStart + size.value)
    if (bodyStart > end) return
    yield { id: id.value, bodyStart, bodyEnd }
    if (unknown) return
    offset = bodyStart + size.value
  }
}

function trackEntryRate(b: Uint8Array, entry: EbmlElement): number | null {
  let trackType: number | null = null
  let audio: EbmlElement | null = null
  for (const el of ebmlElements(b, entry.bodyStart, entry.bodyEnd)) {
    if (el.id === TRACK_TYPE_ID) trackType = b[el.bodyStart]
    else if (el.id === AUDIO_ID) audio = el
  }
  // 1 = video, 2 = audio, 3 = complex (both).
  if (!audio || (trackType !== null && trackType !== 2 && trackType !== 3)) return null
  // SamplingFrequency is a big-endian float; 8000 Hz when absent.
  for (const el of ebmlElements(b, audio.bodyStart, audio.bodyEnd)) {
    if (el.id !== SAMPLING_FREQUENCY_ID) continue
    const view = new DataView(b.buffer, b.byteOffset + el.bodyStart, el.bodyEnd - el.bodyStart)
    return el.bodyEnd - el.bodyStart === 8 ? view.getFloat64(0) : view.getFloat32(0)
  }
  return 8000
}

function matroskaRate(b: Uint8Array): number | null {
  const header = readVint(b, 0, true)
  const headerSize = header && readVint(b, header.length, false)
  if (!header || header.value !== EBML_ID || !headerSize) return null
  const segmentPos = header.length + headerSize.length + headerSize.value
  const segment = readVint(b, segmentPos, true)
  const segmentSize = segment && readVint(b, segmentPos + segment.length, false)
  if (!segment || segment.value !== SEGMENT_ID || !segmentSize) return null
  const start = segmentPos + segment.length + segmentSize.length
  const end = Math.min(b.length, start + segmentSize.value)
  for (const el of ebmlElements(b, start, end)) {
    if (el.id !== TRACKS_ID) continue
    for (const entry of ebmlElements(b, el.bodyStart, el.bodyEnd)) {
      if (entry.id !== TRACK_ENTRY_ID) continue
      const rate = trackEntryRate(b, entry)
      if (rate !== null) return rate
    }
  }
  return null
}
