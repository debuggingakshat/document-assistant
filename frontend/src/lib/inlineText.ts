const ESC_DOLLAR = "\uE002"
const ESC_AST = "\uE000"
const ESC_UND = "\uE001"

export function splitInline(inlineText: string) {
  const sanitized = inlineText.replace(/\\\$/g, ESC_DOLLAR).replace(/\\\*/g, ESC_AST).replace(/\\_/g, ESC_UND)

  const inlineRegex = /(\[\^\d+\]|\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`|\\\(.+?\\\)|\$(?![+−-]?\d|\(\d|\s)[^$\n]*?(?<!\s)\$)/g
  // The capturing group leaves unmatched text at even indexes.
  return sanitized.split(inlineRegex)
}

export function unescapeInline(str: string) {
  return str.replaceAll(ESC_DOLLAR, "$").replaceAll(ESC_AST, "*").replaceAll(ESC_UND, "_")
}
