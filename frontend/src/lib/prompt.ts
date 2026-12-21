// Count Unicode code points like Python, including emoji outside the BMP.
export function promptError(text: string): string | null {
  const trimmed = text.trim()
  if (trimmed.length <= 16_000 || Array.from(trimmed).length <= 16_000) return null
  return "Shorten your message to 16,000 characters or fewer."
}
