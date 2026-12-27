/**
 * DOM-based SVG sanitizer for locally rendered notation proofs.
 *
 * Replaces regex-only filtering (which misses single-quoted/unquoted event
 * handlers, encoded entities and `javascript:` links) with real XML parsing,
 * removal of executable/embed elements, event-handler attributes and dangerous
 * URL schemes, then clean re-serialization.
 */

const FORBIDDEN_ELEMENTS = new Set([
  'script',
  'foreignobject',
  'iframe',
  'frame',
  'frameset',
  'object',
  'embed',
  'applet',
  'link',
  'meta',
  'base',
  'form',
  'input',
  'button',
  'textarea',
  'select',
  'option',
  'audio',
  'video',
  'handler',
  'listener',
])

function isSafeUrl(value: string): boolean {
  const compact = value.replace(/[\s\x00-\x20]+/g, '').toLowerCase()
  if (!compact) return true
  if (compact.startsWith('javascript:') || compact.startsWith('vbscript:')) return false
  if (compact.startsWith('data:') && !compact.startsWith('data:image/png') && !compact.startsWith('data:image/jpeg') && !compact.startsWith('data:image/gif')) {
    return false
  }
  return true
}

function isSafeStyle(value: string): boolean {
  const lower = value.toLowerCase()
  return !lower.includes('expression(') && !lower.includes('javascript:') && !lower.includes('vbscript:')
}

export function sanitizeSvgMarkup(markup: string): string {
  if (!markup || typeof markup !== 'string') return ''
  try {
    const doc = new DOMParser().parseFromString(markup, 'image/svg+xml')
    const root = doc.documentElement
    if (!root || root.localName.toLowerCase() !== 'svg') return ''
    // Guard against XML parsererror documents wrapped in an svg namespace.
    if (root.querySelector('parsererror') && !root.getAttribute('viewBox')) return ''

    const all = Array.from(root.querySelectorAll('*'))
    // Remove forbidden subtrees deepest-first safe order (parents before children removal is fine too).
    for (const el of all) {
      const tag = el.localName.toLowerCase()
      if (FORBIDDEN_ELEMENTS.has(tag)) {
        el.parentNode?.removeChild(el)
        continue
      }
      for (const attr of Array.from(el.attributes)) {
        const name = attr.name.toLowerCase()
        const local = attr.localName.toLowerCase()
        if (name.startsWith('on') || name === 'srcset') {
          el.removeAttributeNode(attr)
          continue
        }
        if (local === 'href') {
          if (!isSafeUrl(attr.value)) el.removeAttributeNode(attr)
          continue
        }
        if (name === 'style' && !isSafeStyle(attr.value)) {
          el.removeAttributeNode(attr)
        }
      }
    }

    for (const attr of Array.from(root.attributes)) {
      const name = attr.name.toLowerCase()
      if (name.startsWith('on')) root.removeAttributeNode(attr)
      if (attr.localName.toLowerCase() === 'href' && !isSafeUrl(attr.value)) root.removeAttributeNode(attr)
    }

    const serialized = new XMLSerializer().serializeToString(root)
    return serialized
  } catch {
    return ''
  }
}
