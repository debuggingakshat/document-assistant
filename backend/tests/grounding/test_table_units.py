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


def test_caption_applies_only_to_the_next_table_with_year_columns():
    table = """The following table shows net sales by category (dollars in millions):

| | | |
|---|---|---|
| | 2023 | 2023 |
| Services (2) | 85,200 | 85,200 |

| Item | 2023 |
| Other | 15,000 |"""
    assert table_units(table) == {("services (2)", "2023", "85,200"): "millions"}
    assert not table_units(table.replace("):", "):\nUnrelated paragraph."))


def test_standalone_caption_and_signed_cells():
    from app.retrieval.table_units import cell_scale

    table = """(in millions)

| Description | 2024 |
|---|---|
| Equipment | (82,999) |"""
    units = table_units(table)
    assert cell_scale("Equipment, 2024 = (82,999).", units) == "millions"
    assert cell_scale("Equipment, 2024 = 82,999.", units) is None
    assert not table_units(table.replace("(in millions)", "Unrelated figures (in millions)"))
    assert not table_units(table + "\n\n" + table.replace("millions", "billions"))
