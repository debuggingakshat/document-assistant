from bs4 import BeautifulSoup

from ingest.sec_table_cleaner import (
    _merge_split_cells,
    clean_sec_html,
    clean_sec_table,
)


def test_merge_split_cells():
    raw = ["iPhone", "$", "201,183", "3", "%", "$", "200,583", "(2)", "%"]
    merged = _merge_split_cells(raw)
    assert merged == ["iPhone", "$201,183", "3%", "$200,583", "(2)%"]


def test_merge_directional_and_points():
    raw = ["Revenue", "$", "60,922", "Up", "126%", "Up", "15.8", "pts"]
    merged = _merge_split_cells(raw)
    assert merged == ["Revenue", "$60,922", "Up 126%", "Up 15.8 pts"]


def test_empty_layout_table_removed():
    soup = BeautifulSoup("<table><tr><td style='width:1%'></td></tr></table>", "lxml")
    t = soup.find("table")
    assert clean_sec_table(t, soup) is None


def test_financial_table_retains_rectangular_shape():
    html = """
    <table>
      <tr><td></td><td>2024</td><td>2023</td></tr>
      <tr><td>Services</td><td>$</td><td>96,169</td><td>$</td><td>85,200</td></tr>
      <tr><td>Total net sales</td><td>391,035</td><td>383,285</td></tr>
    </table>
    """
    soup = BeautifulSoup(html, "lxml")
    clean = clean_sec_table(soup.find("table"), soup)
    assert clean is not None
    assert clean.name == "table"
    rows = clean.find_all("tr")
    assert len(rows) == 3
    # Check header has 3 columns: Description, 2024, 2023
    headers = [th.get_text() for th in rows[0].find_all("th")]
    assert headers == ["Description", "2024", "2023"]
    # Check data rows have 3 cells
    row1 = [td.get_text() for td in rows[1].find_all("td")]
    assert row1 == ["Services", "$96,169", "$85,200"]


def test_clean_sec_html_full_integration():
    html = """
    <html>
      <body>
        <h1>Apple Inc.</h1>
        <table><tr><td>Layout Spacer</td></tr></table>
        <table>
          <tr><td></td><td>2024</td></tr>
          <tr><td>iPhone</td><td>$</td><td>201,183</td></tr>
        </table>
      </body>
    </html>
    """
    cleaned_html = clean_sec_html(html)
    assert "Layout Spacer" in cleaned_html or "table" in cleaned_html
    assert "$201,183" in cleaned_html


def test_period_groups_blanks_units_and_footnotes():
    html = """
    <table>
      <tr><th rowspan="2">In millions</th><th colspan="2">US</th><th colspan="2">EU</th></tr>
      <tr><th>2025</th><th>2024</th><th>2025</th><th>2024</th></tr>
      <tr><td>Income<sup>(1)</sup></td><td></td><td>(1,234)</td><td>—</td><td>25</td></tr>
      <tr><td>Margin</td><td>10%</td><td></td><td>2.5%</td><td></td></tr>
      <tr><td>Total</td><td>1,000</td><td>300</td><td>20</td><td>10</td></tr>
    </table>"""
    soup = BeautifulSoup(clean_sec_html(html), "lxml")
    assert [
        [c.text for c in row.find_all(["th", "td"])] for row in soup.find_all("tr")
    ] == [
        ["In millions", "US 2025", "US 2024", "EU 2025", "EU 2024"],
        ["Income(1)", "", "(1,234)", "—", "25"],
        ["Margin", "10%", "", "2.5%", ""],
        ["Total", "1,000", "300", "20", "10"],
    ]


def test_percentage_table_with_split_negative_and_no_currency():
    html = """<table><tr><td>Margin</td><td colspan="4">2025</td><td>2024</td></tr>
    <tr><td>Total</td><td>(</td><td>12.5</td><td>)</td><td>%</td><td>4%</td></tr></table>"""
    soup = BeautifulSoup(clean_sec_html(html), "lxml")
    assert [c.text for c in soup.select("tbody td")] == ["Total", "(12.5)%", "4%"]


def test_caption_units_follow_only_the_immediate_table():
    table = """<table><tr><td></td><td>2025</td><td>2024</td></tr>
    <tr><td>Revenue</td><td>1,000</td><td>234</td></tr></table>"""
    html = "<p>Net sales (in millions, except percentages):</p>" + table + table
    tables = BeautifulSoup(clean_sec_html(html), "lxml").select("table")
    assert tables[0].th.text == "Description (in millions, except percentages)"
    assert tables[1].th.text == "Description"
