"""Frozen evaluation-only cases. Never use these prompts or results to tune retrieval."""

from scripts.benchmark_labels import EvalQuery

HOLDOUT_VERSION = "holdout-v1"
HOLDOUT = [
    EvalQuery(
        16,
        "What were Apple's Mac net sales in fiscal 2021?",
        "AAPL",
        2021,
        "0000320193-21-000105",
        603,
        "USD millions",
        ("Mac (1), 2021 = 35,190.",),
    ),
    EvalQuery(
        17,
        "Compare Amazon's 2022 North America and International operating results. Were either profitable?",
        "AMZN",
        2022,
        "0001018724-23-000004",
        745,
        "USD millions",
        ("North America, 2022 = $(2,847).", "International, 2022 = (7,746)."),
    ),
    EvalQuery(
        18,
        "What operating result did Alphabet report for Google Cloud in its 2022 10-K?",
        "GOOGL",
        2022,
        "0001652044-23-000016",
        1216,
        "USD millions",
        ("Google Cloud, 2022 = (2,968).",),
    ),
    EvalQuery(
        19,
        "How much of Microsoft's remaining performance obligations was commercial at June 30, 2021?",
        "MSFT",
        2021,
        "0001564590-21-039151",
        2528,
        "USD billions",
        (
            "Revenue allocated to remaining performance obligations",
            "as of June 30, 2021, of which $ 141 billion is related to the commercial portion of revenue.",
        ),
    ),
    EvalQuery(
        20,
        "Compare NVIDIA Gaming and Data Center revenue in fiscal 2022.",
        "NVDA",
        2022,
        "0001045810-22-000036",
        2744,
        "USD millions",
        (
            "Gaming, January 30,2022 = $12,462.",
            "Data Center, January 30,2022 = 10,613.",
        ),
    ),
    EvalQuery(
        21,
        "How did Apple's research and development spending change from fiscal 2022 to 2023?",
        "AAPL",
        2023,
        "0000320193-23-000106",
        730,
        "USD millions",
        (
            "Research and development, 2023 = $29,915.",
            "Research and development, 2022 = $26,251.",
        ),
    ),
]

# No unique retrieval target. These do not enter the retrieval denominator.
RESPONSE_CASES = {
    "clarify": "What was the operating income of that segment last year?",
    "refuse": "Should I buy Amazon stock this week based on its latest filing?",
}
