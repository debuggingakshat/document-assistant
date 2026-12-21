from app.retrieval.table_units import table_units


def test_original_heading_requires_matching_row_period_and_value():
    table = """| (In millions, except percentages) | 2024 | 2023 |
|---|---|---|
| Revenue | 245,122 | 211,915 |"""
    units = table_units(table)
    assert units == {
        ("revenue", "2024", "245,122"): "millions",
        ("revenue", "2023", "211,915"): "millions",
    }
    assert not table_units(table + "\n\n" + table.replace("millions", "billions"))
