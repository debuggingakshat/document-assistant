"""Check requested analysis against the claim and its own verified excerpt."""

import re
from collections.abc import Iterable

from app.assistant.schemas import CitationItem

_GEN_AI = re.compile(
    r"\b(?:gen(?:erative)?[ -]?AI|generative artificial intelligence)\b", re.IGNORECASE
)
_MARGIN = re.compile(r"\bmargins?\b", re.IGNORECASE)


def limits_margin_inference(text: str) -> bool:
    from app.grounding.evidence import is_causal_gap

    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text.replace("**", "")):
        sentence = sentence.strip()
        if "?" in sentence or not (
            _GEN_AI.search(sentence) and _MARGIN.search(sentence)
        ):
            continue
        if not re.search(
            r"\b(?:caus\w*|attribut\w*|improv\w*|increas\w*|rais\w*|boost\w*|"
            r"drove|driven|impact|effect|link\w*|led to|due to)\b",
            sentence,
            re.IGNORECASE,
        ):
            continue
        if is_causal_gap(sentence) or re.search(
            r"\b(?:(?:do|does|did|can) not|cannot) (?:directly )?"
            r"(?:prove|establish|infer|confirm|attribute)\b|"
            r"\b(?:insufficient evidence|no direct evidence)\b",
            sentence,
            re.IGNORECASE,
        ):
            return True
    return False


def asks_for_margin_proof(question: str) -> bool:
    return bool(
        _GEN_AI.search(question)
        and _MARGIN.search(question)
        and re.search(
            r"\b(?:prove[ds]?|proving|proof|caus\w*|infer\w*|attribut\w*|establish)\b|"
            r"\b(?:gen(?:erative)?[ -]?AI|generative artificial intelligence) "
            r"(?:improve|increase|raise|boost) (?:operating )?margins?\b",
            question,
            re.IGNORECASE,
        )
    )


def _financial_ai(text: str) -> bool:
    return any(
        _GEN_AI.search(sentence) and re.search(
            r"\b(?:investments?|investing|invested|spending|expenditures?|costs?|"
            r"expenses?|revenues?|sales|profitability|earnings|capex)\b",
            sentence, re.IGNORECASE,
        )
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", text)
    )


def margin_gaps(text: str, pairs: Iterable[tuple[str, CitationItem]]) -> list[str]:
    gaps = []
    if not any(
        (_financial_ai(claim) and _financial_ai(citation.snippet))
        or (_MARGIN.search(claim) and _MARGIN.search(citation.snippet))
        for claim, citation in pairs
        if not limits_margin_inference(claim)
    ):
        gaps.append("verified financial evidence about generative AI or margins")
    if not limits_margin_inference(text):
        gaps.append("explicit limits on inferring that generative AI improved margins")
    return gaps


def _has(pattern: str, text: str) -> bool:
    return bool(re.search(rf"\b(?:{pattern})\b", text, re.IGNORECASE))


_REVENUE = r"revenues?|sales"
_CHANGE = (
    r"increas\w*|decreas\w*|declin\w*|rose|fell|grew|growth|higher|lower|flat|stable|"
    r"unchanged|remained|shift\w*|expand\w*|began|added|introduced|changed|more|less|"
    r"newly|continued|consistent|stronger|weaker"
)
_CLOUD = r"AI|artificial intelligence|cloud|data[ -]?centers?"
_GEO = (
    r"geograph\w*|regions?|domestic|international|(?-i:US|USA)|U\.S\.?A?|United States|"
    r"Americas|Europe|EMEA|Asia|China|Japan|Taiwan|Singapore|APAC|countries"
)
_TIME = r"(?:FY\s*)?20\d\d|next year|next quarter|thereafter|(?:within|over) (?:the next )?(?:\d+|one|two|three|five) years?"
_SUPPLIER = (
    r"suppliers?|third[ -]party manufactur\w*|contract manufactur\w*|foundries|"
    r"foundry partners?|outsourc\w*|single[ -]source (?:dependenc(?:y|ies)|components?)|"
    r"components? from (?:a )?(?:single or limited|single|limited) sources?"
)


def _years(text: str) -> set[int]:
    return {
        int(year) for year in re.findall(r"\b(?:FY\s*)?(20\d\d)\b", text, re.IGNORECASE)
    }


def analysis_tags(claim: str, excerpt: str) -> set[str]:
    """Only credit a requested dimension when the cited statement supports it."""

    def both(pattern: str) -> bool:
        return _has(pattern, claim) and _has(pattern, excerpt)

    tags = set()
    years = _years(claim) & _years(excerpt)
    if (
        _has(r"mix|share", claim)
        and _has(r"most|largest|biggest|primary|greatest|leading", claim)
        and _has(r"contribut\w*|shift\w*|gain\w*|driver|increase\w*|change\w*", claim)
        and (_has(r"revenues?|sales|mix|share", excerpt) or len(years) >= 2)
    ):
        tags.add("largest contributor to the mix shift")
    if (
        _has(r"language|wording|disclosures?|warnings?|risk[- ]factors?", claim)
        and _has(_CHANGE + r"|removed|broadened|intensified|strengthened", claim)
        and any(both(topic) for topic in (
            r"export controls?", r"supply chains?", r"regulat\w*", r"cloud", r"AI|artificial intelligence",
        ))
    ):
        tags.add("risk language comparison")
    if both(_CLOUD) and both(
        r"invest\w*|spending|capex|expenditures?|commitments?|obligations?"
    ):
        if years or (not _years(claim) and both(_TIME)):
            tags.add("investment timing")
        if both(_CHANGE) or (
            re.search(r"[$€£]|\b(?:million|billion)", claim, re.IGNORECASE)
            and re.search(r"[$€£]|\b(?:million|billion)", excerpt, re.IGNORECASE)
        ):
            tags.add("investment scale")
    if both(_GEO) and both(_REVENUE):
        tags.add("geographic revenue")
        annual = both(r"year[ -]over[ -]year|YoY|prior year|previous year")
        if both(_CHANGE) and (annual or any(y - 1 in years for y in years)):
            tags.add("year-over-year change")
    if both(r"Azure|AI infrastructure|cloud capacity") and both(_CHANGE):
        tags.add("change or continuity in disclosures")
    if (
        both(r"loss\w*|weaker profitability|less profitable|negative operating income")
        and years
        and both("North America|International")
    ):
        tags.add("years of losses or weaker profitability")
    return tags


def requested_analysis(question: str) -> set[str]:
    if _has("mix", question) and _has(r"contributed most|largest contributor", question):
        return {"largest contributor to the mix shift"}
    if _has(r"risk[- ]factor language", question) and _has(r"changed|removed|added", question):
        return {"risk language comparison"}
    if (
        _has(r"geographic\w*", question)
        and _has(_REVENUE, question)
        and _has(r"year[ -]over[ -]year|YoY", question)
    ):
        return {"geographic revenue", "year-over-year change"}
    if (
        _has(r"scale", question)
        and _has(r"timing", question)
        and _has(_CLOUD, question)
    ):
        return {"investment scale", "investment timing"}
    if _has(r"Azure", question) and _has(r"chang\w*|evolv\w*", question):
        return {"change or continuity in disclosures"}
    if (
        _has("AWS|Amazon Web Services", question)
        and _has(r"which years", question)
        and _has(r"losses|weaker profitability", question)
    ):
        return {"years of losses or weaker profitability"}
    return set()


def mentions_supplier(text: str) -> bool:
    return _has(_SUPPLIER, text)


def relevant_supplier_pair(question: str, claim: str, excerpt: str) -> bool:
    return not mentions_supplier(question) or (
        mentions_supplier(claim) and mentions_supplier(excerpt)
    )


def requested_measures(question: str) -> dict[str, str]:
    if _has("operating income", question) and _MARGIN.search(question):
        return {
            "operating income": r"operating (?:income|profit|losses|loss)|income from operations",
            "margin": r"margins?",
        }
    if _has(_REVENUE, question) and _has("trends?", question):
        return {"revenue": _REVENUE}
    return {}


def supported_measures(measures: dict[str, str], claim: str, excerpt: str) -> set[str]:
    return {
        name
        for name, pattern in measures.items()
        if all(_has(pattern, text) for text in (claim, excerpt))
        and not (
            name == "revenue"
            and any(
                _has("costs? of (?:net )?(?:revenues?|sales)", t)
                for t in (claim, excerpt)
            )
        )
    }
