import { splitInline, unescapeInline } from "./inlineText.ts"

function splitRow(line: string): string[] {
  const cells: string[] = []
  let cell = ""
  let escaped = false
  for (const char of line.slice(1)) {
    if (char === "|" && !escaped) {
      cells.push(cell.trim())
      cell = ""
    } else if (char === "|") {
      cell = cell.slice(0, -1) + "|"
    } else {
      cell += char
    }
    escaped = char === "\\" && !escaped
  }
  if (cell) cells.push(cell.trim())
  return cells
}

export function parseFinancialTable(source: string) {
  const lines = source.trim().split(/\r?\n/).map(line => line.trim())
  if (lines.some(line => !line.startsWith("|") || !line.endsWith("|"))) return null
  const [headers, separators, ...rows] = lines.map(splitRow)
  if (!headers.length || separators?.length !== headers.length ||
      !separators.every(value => /^:?-+:?$/.test(value)) ||
      rows.some(row => row.length !== headers.length)) return null

  const alignments = separators.map(value =>
    value.endsWith(":") ? value.startsWith(":") ? "center" : "right" : "left"
  )
  return { headers, alignments, rows }
}

export function isFinancialNumber(value: string) {
  return /^(?:[+−-]?[$€£¥₹]?|[$€£¥₹][+−-]?) *\d+(?:,\d{3})*(?:\.\d+)?%?$/.test(value)
}

function spreadsheetCell(cell: string) {
  // Keep citation markers and TeX source, stripping only presentation markup.
  const value = splitInline(cell).map((part, index) => {
    if (index % 2 === 0) return part
    if (part.startsWith("**")) return part.slice(2, -2)
    if (part.startsWith("*") || part.startsWith("`")) return part.slice(1, -1)
    return part
  }).map(unescapeInline).join("").replace(/[\t\r\n]/g, " ").trim()
  // Model output is untrusted. Preserve signed numbers but keep formulas inert.
  const text = /^[=+@-]./.test(value) && !isFinancialNumber(value) ? "'" + value : value
  return text.includes('"') ? '"' + text.replaceAll('"', '""') + '"' : text
}

export function tableTsv(rows: string[][]) {
  return rows.map(row => row.map(spreadsheetCell).join("\t")).join("\n")
}
