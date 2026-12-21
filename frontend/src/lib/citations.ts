import type { Citation } from "@/lib/api"

export function citationDetails(citation: Citation | null): string {
  const year = citation?.fiscal_year
  return [
    citation?.filing_type,
    year ? `FY${year}` : null,
    citation?.section,
    citation?.page ? `p. ${citation.page}` : null,
  ].filter(Boolean).join(" · ") || "Filing details unavailable"
}

export function citationQuote(citation: Citation | null): string {
  return citation?.snippet?.trim() || citation?.excerpt?.trim() || ""
}

export function indexCitations(rows: Citation[] = []) {
  const sources = new Map<number, Citation>()
  const seen = new Set<number>()
  for (const row of rows) {
    const index = row.citation_index
    if (!Number.isInteger(index) || index < 1 || index > 2_147_483_647) continue
    // A duplicate makes the marker ambiguous even if only one row has text.
    if (seen.has(index)) {
      sources.delete(index)
      continue
    }
    seen.add(index)
    if (citationQuote(row)) sources.set(index, row)
  }
  return sources
}

export function filingLink(citation: Citation | null): string | undefined {
  const url = citation?.source_url
  return url && /^https:\/\/www\.sec\.gov\/Archives\/edgar\/data\/\d+\/\d+\/[\w.-]+$/.test(url)
    ? url
    : undefined
}
