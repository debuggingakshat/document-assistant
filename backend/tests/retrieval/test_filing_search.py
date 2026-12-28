"""Synthetic checks for the offline filing search experiment."""

from scripts.filing_search import Filing, LocalSearch


def row(text):
    return {"chunk_text": text, "metadata": {"headings": []}}


def test_period_and_units():
    filing = Filing(
        [
            row("Gross margin, 2020 = 12%."),
            row("Gross margin, 2021 = 32%."),
            row("Gross margin, 2021 = $312."),
        ]
    )
    assert filing.rank("Gross margin in dollars", 2021)[0][1] == 2
    assert filing.rank("What percentage was gross margin?", 2021)[0][1] == 1


def test_narrative():
    f = Filing(
        [
            row("Shipping costs, 2021 = $31."),
            row("Port disruptions could affect shipping by delaying orders."),
        ]
    )
    assert f.rank("How could port disruptions affect shipping?", 2021)[0][1] == 1


def test_route_and_limit():
    search = LocalSearch(
        {
            key: {
                "doc": {"ticker": key[:-4]},
                "rows": [row("Sales, 2024 = $10.") for _ in range(8)],
            }
            for key in ["AMZN2024", "AAPL2023", "AAPL2024"]
        }
    )
    results = search.search("What were Apple's sales in fiscal 2024?")
    assert len(results) == 5
    assert {key for _, key, _ in results} == {"AAPL2024"}
    assert search.search("Hello") == []


def test_no_matching_vocabulary():
    assert Filing([row("Plant and equipment")]).rank("unknown", 2021) == []
