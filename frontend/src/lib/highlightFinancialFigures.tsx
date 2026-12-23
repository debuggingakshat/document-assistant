/**
 * Highlights dollar values, numbers, shares, percentages, and fiscal years in text.
 */
export function highlightFinancialFigures(text: string): React.ReactNode {
  if (!text) return null
  const numRegex =
    /(\$[\d,]+(?:\.\d+)?(?:\s*(?:billion|million|trillion|thousand))?|\b\d+(?:,\d{3})*(?:\.\d+)?%|\b\d+(?:,\d{3})*(?:\.\d+)?\s*(?:billion|million|shares|common shares)\b|\b(?:FY)?20\d{2}\b)/gi

  const parts = text.split(numRegex)
  return parts.map((part, i) => {
    if (i % 2 === 1) {
      return (
        <mark
          key={i}
          className="rounded bg-primary/20 text-primary font-mono font-bold px-1 py-0.5 mx-0.5 border border-primary/30 inline-block shadow-2xs"
        >
          {part}
        </mark>
      )
    }
    return <span key={i}>{part}</span>
  })
}
