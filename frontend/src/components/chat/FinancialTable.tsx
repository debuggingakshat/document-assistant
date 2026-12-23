import { parseFinancialTable, tableTsv, isFinancialNumber } from "@/lib/financialTable"
import React, { useMemo, useState } from "react"
import { Check, Copy, FileSpreadsheet } from "lucide-react"
import { cn } from "@/lib/utils"

interface FinancialTableProps {
  rawMarkdownTable: string
  renderInlineFormatted: (text: string) => React.ReactNode
  tableIndex?: number
}

export function FinancialTable({
  rawMarkdownTable,
  renderInlineFormatted,
  tableIndex = 1,
}: FinancialTableProps) {
  const [copied, setCopied] = useState(false)

  const parsed = useMemo(() => parseFinancialTable(rawMarkdownTable), [rawMarkdownTable])

  if (!parsed) {
    return (
      <pre className="my-2 overflow-x-auto rounded-lg bg-muted p-3 font-mono text-xs">
        {rawMarkdownTable}
      </pre>
    )
  }

  const { headers, alignments, rows } = parsed

  // Copy table as clean TSV (Tab-Separated Values) for direct paste into Excel / Sheets
  async function handleCopyTable() {
    try {
      await navigator.clipboard.writeText(tableTsv([headers, ...rows]))
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    } catch {
      window.alert("Could not copy the table. Select the cells and copy them manually.")
    }
  }

  return (
    <div className="my-4 max-w-full overflow-hidden contrast-more:border-current forced-colors:border-current rounded-xl border border-border/80 bg-card shadow-xs transition-all group/table">
      {/* Top Table Utility Toolbar */}
      <div className="flex flex-wrap gap-2 items-center justify-between border-b border-border/60 bg-muted/50 px-3.5 py-2 text-xs">
        <div className="flex flex-wrap items-center gap-2 text-foreground">
          <FileSpreadsheet className="size-3.5 text-primary shrink-0" />
          <span className="font-semibold text-foreground text-[11.5px]">
            Financial Table {tableIndex > 1 ? `#${tableIndex}` : ""}
          </span>
          <span className="font-mono text-[10px] text-muted-foreground">
            ({rows.length} rows · {headers.length} cols)
          </span>
        </div>

        <button
          type="button"
          onClick={handleCopyTable}
          className="inline-flex items-center gap-1.5 rounded-md border border-border/70 bg-card px-2 py-1 text-[11px] font-medium text-muted-foreground contrast-more:text-foreground transition-all hover:bg-muted hover:text-foreground cursor-pointer shadow-2xs"
          title="Copy table formatted for Excel or Google Sheets"
        >
          {copied ? (
            <>
              <Check className="size-3 text-emerald-500" />
              <span className="text-emerald-600 dark:text-emerald-400 font-medium">
                Copied TSV
              </span>
            </>
          ) : (
            <>
              <Copy className="size-3" />
              <span>Copy Table</span>
            </>
          )}
        </button>
      </div>

      {/* Horizontal Scroll Table Wrapper */}
      <div role="region" aria-label={`Financial table ${tableIndex}`} tabIndex={0} className="overflow-x-auto table-scrollbar pb-1.5 focus-visible:outline-2 focus-visible:-outline-offset-2">
        <table className="min-w-full divide-y divide-border/70 text-left text-[12.5px] border-collapse">
          <thead>
            <tr className="bg-muted/70 divide-x divide-border/40">
              {headers.map((header, colIdx) => {
                const align = alignments[colIdx] || "left"
                const isFY = /FY\d{4}|Q[1-4]\s*\d{4}|\d{4}/i.test(header)

                return (
                  <th
                    key={colIdx}
                    scope="col"
                    className={cn(
                      "px-3.5 py-2.5 font-mono text-[11px] font-semibold text-foreground tracking-tight contrast-more:border contrast-more:border-current forced-colors:border max-w-64 wrap-anywhere",
                      align === "right" && "text-right",
                      align === "center" && "text-center",
                      align === "left" && "text-left"
                    )}
                  >
                    {isFY ? (
                      <span className="rounded bg-primary/10 text-primary contrast-more:text-foreground px-1.5 py-0.5 font-bold">
                        {renderInlineFormatted(header)}
                      </span>
                    ) : (
                      renderInlineFormatted(header)
                    )}
                  </th>
                )
              })}
            </tr>
          </thead>

          <tbody className="divide-y divide-border/50">
            {rows.map((row, rowIdx) => {
              const firstCellClean = (row[0] || "").replace(/\*\*/g, "").toLowerCase()
              const isTotalRow =
                firstCellClean.includes("total") ||
                firstCellClean.includes("consolidated") ||
                firstCellClean.includes("net income") ||
                firstCellClean.includes("operating income")

              return (
                <tr
                  key={rowIdx}
                  className={cn(
                    "divide-x divide-border/30 transition-colors",
                    isTotalRow
                      ? "bg-muted/60 font-semibold border-t-2 border-border/80 text-foreground"
                      : "odd:bg-card even:bg-muted/15 hover:bg-muted/30"
                  )}
                >
                  {row.map((cell, colIdx) => {
                    const align = alignments[colIdx] || "left"
                    const isNum = isFinancialNumber(cell.replace(/[*()]/g, ""))

                    return (
                      <td
                        key={colIdx}
                        className={cn(
                          "px-3.5 py-2.5 text-foreground contrast-more:border contrast-more:border-current forced-colors:border",
                          isNum ? "whitespace-nowrap font-mono tabular-nums text-[12px]" : "min-w-28 max-w-64 wrap-anywhere",
                          align === "right" && "text-right",
                          align === "center" && "text-center",
                          align === "left" && "text-left",
                          isTotalRow && "font-semibold text-foreground"
                        )}
                      >
                        {renderInlineFormatted(cell)}
                      </td>
                    )
                  })}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </div>
  )
}
