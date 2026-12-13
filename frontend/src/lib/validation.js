export const INVALID_YOUTUBE_URL_MESSAGE =
  'Please enter a valid YouTube video link (e.g. https://youtube.com... or youtu.be/...)'

export function isValidYouTubeUrl(url) {
  if (!url || typeof url !== 'string') return false
  const trimmed = url.trim()
  const pattern =
    /^(https?:\/\/)?(www\.|m\.)?(youtube\.com\/(watch\?v=|embed\/|v\/|shorts\/)|youtu\.be\/)[0-9A-Za-z_-]{11}([&?/].*)?$/
  return pattern.test(trimmed)
}
