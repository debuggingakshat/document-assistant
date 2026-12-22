"""Versioned retrieval targets from the six local SEC 10-Ks.

Each line number points to the first relevant row in data/markdown/<FY>.
Terms preserve the Docling serialization, including parentheses for outflows.
"""

import re
from dataclasses import dataclass

from app.retrieval.models import FusedChunk, RetrievedChunk, RetrievedPassage

LABEL_VERSION = "filings-v2"


@dataclass(frozen=True)
class EvalQuery:
    id: int
    query: str
    ticker: str
    fiscal_year: int
    accession: str
    source_line: int
    units: str
    target_terms: tuple[str, ...]

    def matches(self, item: RetrievedChunk | FusedChunk | RetrievedPassage) -> bool:
        chunk = item.chunk if isinstance(item, FusedChunk) else item
        if isinstance(chunk, RetrievedPassage):
            accession = chunk.accession_number
            evidence = chunk.text
        else:
            accession = chunk.metadata.get("accession_number")
            evidence = chunk.chunk_text
        if (
            chunk.ticker != self.ticker
            or chunk.fiscal_year != self.fiscal_year
            or chunk.filing_type != "10-K"
            or accession != self.accession
        ):
            return False
        text = " ".join(evidence.split())
        return all(
            re.search(r"(?<!\w)" + re.escape(term) + r"(?!\d)", text)
            for term in self.target_terms
        )


BENCHMARK_QUERIES = [
    EvalQuery(
        1,
        "Apple iPhone net sales revenue fiscal 2024",
        "AAPL",
        2024,
        "0000320193-24-000123",
        678,
        "USD millions",
        ("iPhone, 2024 = $201,183.",),
    ),
    EvalQuery(
        2,
        "Apple Services net sales and App Store growth 2024",
        "AAPL",
        2024,
        "0000320193-24-000123",
        682,
        "USD millions",
        (
            "Services (1), 2024 = 96,169.",
            "Services net sales increased during 2024 compared to 2023 due primarily to higher net sales from advertising, the App Store",
        ),
    ),
    EvalQuery(
        3,
        "Apple cash dividends and share repurchases 2024",
        "AAPL",
        2024,
        "0000320193-24-000123",
        1042,
        "USD millions",
        (
            "Payments for dividends and dividend equivalents, September 28,2024 = (15,234).",
            "Repurchases of common stock, September 28,2024 = (94,949).",
        ),
    ),
    EvalQuery(
        4,
        "Amazon AWS net sales and segment operating income 2024",
        "AMZN",
        2024,
        "0001018724-25-000004",
        2214,
        "USD millions",
        (
            "AWS, 2024 = .",
            "Net sales, 2024 = $107,556.",
            "Operating income, 2024 = $39,834.",
        ),
    ),
    EvalQuery(
        5,
        "Amazon North America operating income or losses 2023",
        "AMZN",
        2023,
        "0001018724-24-000008",
        779,
        "USD millions",
        ("North America, 2023 = $14,877.",),
    ),
    EvalQuery(
        6,
        "Amazon purchases of property and equipment capital expenditures 2024",
        "AMZN",
        2024,
        "0001018724-25-000004",
        1115,
        "USD millions",
        ("Purchases of property and equipment, 2024 = (82,999).",),
    ),
    EvalQuery(
        7,
        "Microsoft Azure and Intelligent Cloud revenue growth 2024",
        "MSFT",
        2024,
        "0000950170-24-087843",
        1232,
        "USD billions and percent",
        (
            "Intelligent Cloud Revenue increased $17.5 billion or 20%.",
            "Azure and other cloud services revenue grew 30%",
        ),
    ),
    EvalQuery(
        8,
        "Microsoft cash payments for property and equipment capex 2024",
        "MSFT",
        2024,
        "0000950170-24-087843",
        1757,
        "USD millions",
        ("Additions to property and equipment, 2024 = (44,477).",),
    ),
    EvalQuery(
        9,
        "Microsoft commercial remaining performance obligations RPO 2024",
        "MSFT",
        2024,
        "0000950170-24-087843",
        2765,
        "USD billions",
        (
            "Revenue allocated to remaining performance obligations",
            "as of June 30, 2024, of which $ 269 billion is related to the commercial portion of revenue.",
        ),
    ),
    EvalQuery(
        10,
        "NVIDIA Data Center compute and networking revenue 2025",
        "NVDA",
        2025,
        "0001045810-25-000023",
        2875,
        "USD millions",
        (
            "Data Center, Jan 26, 2025 = $115,186.",
            "Compute, Jan 26, 2025 = 102,196.",
            "Networking, Jan 26, 2025 = 12,990.",
        ),
    ),
    EvalQuery(
        11,
        "NVIDIA customer concentration percentage 2025",
        "NVDA",
        2025,
        "0001045810-25-000023",
        2864,
        "percent of revenue",
        (
            "Year EndedJan 26, 2025Jan 28, 2024Direct Customer A12 %",
            "Direct Customer B11 %13 %Direct Customer C11 %",
        ),
    ),
    EvalQuery(
        12,
        "Alphabet Google Cloud revenues and operating profit 2024",
        "GOOGL",
        2024,
        "0001652044-25-000014",
        3019,
        "USD millions",
        ("Google Cloud, 2024 = 43,229.", "Google Cloud, 2024 = 6,112."),
    ),
    EvalQuery(
        13,
        "Alphabet YouTube advertising revenues 2024",
        "GOOGL",
        2024,
        "0001652044-25-000014",
        1099,
        "USD millions",
        ("YouTube ads, 2024 = 36,147.",),
    ),
    EvalQuery(
        14,
        "Alphabet Google Services revenue breakdown 2024",
        "GOOGL",
        2024,
        "0001652044-25-000014",
        1098,
        "USD millions",
        (
            "Google Search & other, 2024 = $198,084.",
            "YouTube ads, 2024 = 36,147.",
            "Google Network, 2024 = 30,359.",
            "Google subscriptions, platforms, and devices, 2024 = 40,340.",
            "Google Services total, 2024 = 304,930.",
        ),
    ),
    EvalQuery(
        15,
        "NVIDIA research and development expense expansion 2025",
        "NVDA",
        2025,
        "0001045810-25-000023",
        1282,
        "USD millions and percent",
        (
            "Research and development expenses, Jan 26, 2025 = $12,914.",
            "Research and development expenses, %Change = 49%.",
        ),
    ),
]
