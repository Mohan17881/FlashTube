export function cn(...inputs) {
  const out = []
  const walk = (value) => {
    if (!value) return
    if (typeof value === 'string') out.push(value)
    else if (Array.isArray(value)) value.forEach(walk)
    else if (typeof value === 'object') {
      Object.entries(value).forEach(([key, enabled]) => {
        if (enabled) out.push(key)
      })
    }
  }
  inputs.forEach(walk)
  return out.join(' ')
}
