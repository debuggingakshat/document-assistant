"""Conservative checks for explicit filing comparisons."""

import re
from collections.abc import Iterator

from app.assistant.analysis_coverage import (
    analysis_tags,
    asks_for_margin_proof,
    margin_gaps,
    mentions_supplier,
    relevant_supplier_pair,
    requested_analysis,
    requested_measures,
    supported_measures,
)
from app.assistant.measure_coverage import PERIOD, measure_gaps
from app.assistant.schemas import CitationItem, GroundedAnswer
from app.assistant.temporal import paired_warning, wording_change
from app.financial_rows import BREAKDOWNS
from app.issuers import (
    CLAIM_BREAK,
    COVERED_TICKERS,
    asks_for_full_group,
    claim_text,
    covered_tickers,
    join_suffix_wraps,
    licensing_counterparty,
    reporting_issuers,
)
from app.periods import asks_for_latest_filing, fiscal_filter
from app.retrieval.models import RetrievedPassage

_TOPICS = {
    "capital expenditures": re.compile(
        r"\b(?:capex|capital (?:expenditures?|spending)|(?:additions to|purchases of) "
        r"property,? (?:plant,? )?and equipment)\b",
        re.IGNORECASE,
    ),
    "purchase commitments": re.compile(
        r"\b(?:(?:purchase|capacity|supply) (?:commitments?|obligations?)|"
        r"committed .{0,60}for (?:the )?construction)\b",
        re.IGNORECASE,
    ),
}


_DISCLOSURES = {
    "NVDA": {
        "Data Center": r"data[ -]?centers?",
        "demand": r"demand",
        "customer concentration": r"customer concentration|concentration of customers|major customers?",
        "supply constraints": r"supply (?:constraints?|limitations?|shortages?)|constrained supply",
    },
    "MSFT": {
        "Azure": "Azure",
        "AI infrastructure": r"(?:AI|artificial intelligence) (?:cloud )?infrastructure|"
        r"(?:cloud )?infrastructure for (?:AI|artificial intelligence)(?: workloads)?",
        "cloud capacity": r"(?:cloud|data[ -]?center|server) capacity|capacity constraints?|"
        r"data[ -]?centers?(?: operations)? (?:depend|rely) on (?:(?:the )?availability of )?"
        r"[^.!?]{0,120}(?:energy|power|servers?|land)",
    },
}
_FILING_SPAN = re.compile(
    r"\b(?:FY\s*|fiscal\s+)?(20\d{2})\s*(?:[-–—]|through|to)\s*"
    r"(?:FY\s*|fiscal\s+)?(20\d{2})\b",
    re.IGNORECASE,
)


def _period_gaps(periods: dict[str, set[str]], endpoints: set[str]) -> set[str]:
    if endpoints:
        return {
            f"{name} FY{year}"
            for name, supported in periods.items()
            for year in endpoints - supported
        }
    return {
        f"{name} across two cited years"
        for name, supported in periods.items()
        if len(supported) < 2
    }


def _requested_topics(
    question: str, labels: dict[str, str]
) -> dict[str, re.Pattern[str]]:
    requested = {}
    for name, aliases in labels.items():
        pattern = re.compile(rf"\b(?:{aliases})\b", re.IGNORECASE)
        if pattern.search(question):
            requested[name] = pattern
    return requested if len(requested) >= 2 else {}


def _breakdown_topics(question: str, issuer: str) -> dict[str, re.Pattern[str]]:
    if not re.search(
        r"\b(?:revenues?|sales|operating income|margins?)\b", question, re.IGNORECASE
    ):
        return {}
    return _requested_topics(question, BREAKDOWNS.get(issuer, {}))


_LANGUAGE = re.compile(r"\b(?:wording|language|tone|warnings?|risk[ -]factor disclosures?)\b", re.IGNORECASE)
_CHANGE = re.compile(
    r"\b(?:more urgent|less urgent|stronger|weaker|strengthened|softened|"
    r"intensified|heightened|escalated|unchanged|remained (?:similar|consistent|stable)|"
    r"no (?:material |meaningful )?change|(?:increased|decreased) urgency)\b",
    re.IGNORECASE,
)


def asks_about_urgency(question: str) -> bool:
    return bool(
        _LANGUAGE.search(question)
        and re.search(r"\b(?:urgency|urgent)\b", question, re.IGNORECASE)
        and re.search(
            r"\b(?:over time|chang\w*|became|become|earlier|later|since|from .{0,20} to)\b",
            question,
            re.IGNORECASE,
        )
    )


def _group_filings(question: str) -> set[int]:
    if asks_for_latest_filing(question):
        year = fiscal_filter(question)
        return {year} if year else set()
    # A numerical comparison can come from a single filing's historical columns.
    if _LANGUAGE.search(question):
        span = re.search(
            r"\bbetween (?:FY)?(20\d\d) and (?:FY)?(20\d\d)\b", question, re.IGNORECASE
        )
        if span:
            return {int(year) for year in span.groups()}
    return set()


# Capture an empty style for plain conjunctions, otherwise require the same
# closing delimiter. Keep the original text and marker offsets intact.
_LABEL = r"\[\^[0-9]{1,10}\]"
_LABEL_SEPARATOR = r",?(?:[ \t]+and)?[ \t]*"
_LABEL_LIST = rf"{_LABEL}(?:{_LABEL_SEPARATOR}{_LABEL})*"
# Each marker inside parentheses can have its own matching Markdown delimiters.
_STYLE = r"(?:\*{1,2}|_{1,2})?"
_PAREN_LIST = (
    rf"(?P<first>{_STYLE}){_LABEL}(?P=first)"
    rf"(?:{_LABEL_SEPARATOR}(?P<item>{_STYLE}){_LABEL}(?P=item))*"
)
_CITATION_START = re.compile(rf"{_STYLE}(?:\([ \t]*{_STYLE})?{_LABEL}")
# Match the outer emphasis independently of styles inside the parentheses.
_PAREN_CITATION = (
    rf"(?P<outer>{_STYLE})\([ \t]*"
    rf"(?:(?P<inner>\*{{1,2}}|_{{1,2}}){_LABEL_LIST}(?P=inner)|{_PAREN_LIST})"
    r"[ \t]*\)(?P=outer)"
)
_CLAIM_BOUNDARY = re.compile(
    rf",?\s+(?P<contrast>{_STYLE})(?:but|whereas|while)(?P=contrast)\s+"
    rf"|(?P<citation>{_PAREN_CITATION}|(?P<style>\*{{1,2}}|_{{1,2}}){_LABEL_LIST}(?P=style)|{_LABEL})"
    rf"(?:,?\s+(?P<join>{_STYLE})and(?P=join)\s+|,\s+|[ \t]*[—–][ \t]*)",
    re.IGNORECASE,
)


_ISSUER_REFERENCE = re.compile(
    r"^(?:(?:while|whereas|but)\s+)?(?:its|the company(?:['’]s)?|it(?=\s+(?:reported|spent|disclosed|recorded)))\b",
    re.IGNORECASE,
)


def _comparison_text(text: str) -> str:
    # Only unwrap paired italics at word boundaries, not arithmetic or footnotes.
    return re.sub(
        r"(?<![\w\\])\*([^\s*](?:[^*\n]*[^\s*])?)\*(?!\w)", r"\1", claim_text(text)
    )


def _comparison_parts(text: str, labels: set[str]) -> Iterator[tuple[str, bool, set[str]]]:
    from app.grounding.evidence import inline_markers, states_evidence_gap, valid_label

    previous: set[str] = set()
    for sentence in re.split(r"(\n+)|" + CLAIM_BREAK, join_suffix_wraps(text)):
        if not sentence:
            continue
        if sentence.startswith("\n"):
            previous = set()
            continue
        if "?" in sentence:
            previous = set()
            yield sentence, True, covered_tickers(sentence)
            continue
        # Contrast words separate claims. A comma, dash or "and" needs a preceding
        # citation so shared subjects and lists of measures stay together.
        clauses = []
        start = 0
        for boundary in _CLAIM_BOUNDARY.finditer(sentence):
            citation = boundary["citation"]
            # Keep separators between citations inside the evidence list.
            if citation and _CITATION_START.match(sentence, boundary.end()):
                continue
            if citation and not all(valid_label(label) for label in re.findall(_LABEL, citation)):
                continue
            end = boundary.end("citation") if citation else boundary.start()
            clauses.append(sentence[start:end])
            start = boundary.end()
        clauses.append(sentence[start:])
        # An unnamed aside must not merge independently attributed claims.
        # A shared trailing citation alone does not establish separate claims.
        if len(clauses) > 1 and not (
            sum(bool(covered_tickers(_comparison_text(clause))) for clause in clauses) >= 2
            or sum(bool(inline_markers(clause) & labels) for clause in clauses) >= 2
        ):
            clauses = [sentence]
        subjects: set[str] = set()
        for clause in clauses:
            plain = _comparison_text(clause).strip()
            # A partner can be the only explicit name in a pronoun-led claim.
            named = reporting_issuers(plain)
            if not named and len(previous) == 1 and _ISSUER_REFERENCE.match(plain):
                named = previous
            elif not named and covered_tickers(plain):
                # Partner names alone cannot establish who reported the measure.
                previous = set()
                continue
            yield clause, states_evidence_gap(plain), named
            subjects.update(named)
            previous = named
        if len(subjects) > 1:
            previous = set()


def _is_trend(part: str) -> bool:
    return bool(
        (_LANGUAGE.search(part) or re.search(r"\bdisclosures?\b", part, re.IGNORECASE))
        and (
            _CHANGE.search(part)
            or re.search(
                r"\b(?:similarly urgent|comparable in urgency|similar in urgency|equally urgent|newly introduced|first introduced|was removed)\b",
                part,
                re.IGNORECASE,
            )
        )
        and not re.search(
            r"\b(?:whether|unclear|cannot|inconclusive)\b", part, re.IGNORECASE
        )
    )


def _supports_trend(part: str, citations: list[CitationItem]) -> bool:
    # Two filing dates alone cannot establish that a warning was repeated.
    if re.search(r"\b(?:unchanged|no change)\b(?! in urgency\b)", part, re.IGNORECASE):
        quotes = {" ".join(c.snippet.split()) for c in citations}
        if len(quotes) != 1 or "" in quotes:
            return False
    years = {c.fiscal_year for c in citations}
    return len(years) >= 2 and {int(y) for y in PERIOD.findall(part)} <= years


def _disclosure_supported(
    plain: str, named: set[str], local: list[CitationItem]
) -> bool:
    if re.search(
        r"\b(?:risk[- ]factors?|warnings?|disclosures?|language|wording)\b",
        plain,
        re.IGNORECASE,
    ) and re.search(
        r"\b(?:added|removed|newly|introduced|eliminated|changed|expanded|narrowed|broadened)\b",
        plain,
        re.IGNORECASE,
    ):
        # A direct filing statement may itself describe a change.
        plain = re.sub(_LABEL, "", plain)
        if any(plain.strip(" .") == c.snippet.strip(" .") for c in local):
            return True
        if not local or re.search(
            r"\b(?:removed|eliminated|first|newly|introduced)\b", plain, re.IGNORECASE
        ):
            return False
        for issuer in named or {c.ticker for c in local}:
            pair = [c for c in local if c.ticker == issuer]
            if not _supports_trend(plain, pair):
                return False
            pair.sort(key=lambda c: c.fiscal_year)
            kind = wording_change(pair[0].snippet, pair[-1].snippet)
            if kind in {"insufficient", "identical"}:
                return False
            if (
                re.search(r"\b(?:expanded|broadened|added)\b", plain, re.IGNORECASE)
                and kind != "expanded"
            ):
                return False
            if "narrowed" in plain.lower() and kind != "narrowed":
                return False
    return True


def supported_trends(answer: GroundedAnswer, question: str = "") -> GroundedAnswer:
    """Drop unsupported urgency conclusions without borrowing nearby references."""
    from app.grounding.evidence import inline_markers

    sources = {c.citation_label: c for c in answer.citations}

    def supported(line: str) -> bool:
        for part, unanswered, named in _comparison_parts(line, set(sources)):
            plain = _comparison_text(part)
            if unanswered:
                continue
            if not _is_trend(plain):
                local = [sources[k] for k in inline_markers(part) & sources.keys()]
                if not _disclosure_supported(plain, named, local):
                    return False
                continue
            # Other supported topics can remain visible but cannot satisfy supplier coverage.
            supplier_claim = mentions_supplier(question) and mentions_supplier(
                _comparison_text(part)
            )
            evidence: dict[str, list[CitationItem]] = {}
            for label in inline_markers(part) & sources.keys():
                source = sources[label]
                if not supplier_claim or mentions_supplier(
                    _comparison_text(source.snippet)
                ):
                    evidence.setdefault(source.ticker.upper(), []).append(source)
            if not evidence or any(
                not _supports_trend(part, evidence.get(issuer, []))
                or not paired_warning(_comparison_text(part), evidence.get(issuer, []))
                for issuer in named or evidence.keys()
            ):
                return False
        return True

    # One model row may contain several independently cited sentences.
    kept = []
    changed = False
    for line in answer.answer.splitlines():
        sentences = re.split(CLAIM_BREAK, line)
        valid = [sentence for sentence in sentences if supported(sentence)]
        if len(valid) == len(sentences):
            kept.append(line)
        else:
            changed = True
            if valid:
                kept.append(" ".join(valid))
    if not changed:
        return answer
    text = "\n".join(kept).strip() or (
        "I cannot verify the change in urgency from the retrieved passages."
        if asks_about_urgency(question) or not question
        else "I cannot verify the change in disclosure from the retrieved passages."
    )
    used = inline_markers(text)
    return answer.model_copy(
        update={
            "answer": text,
            "citations": [c for label, c in sources.items() if label in used],
            "has_sufficient_evidence": False,
        }
    )


def comparison_gaps(
    question: str, answer: GroundedAnswer, *, verified: list[CitationItem] | None = None
) -> list[str]:
    from app.grounding.evidence import inline_markers

    question = _comparison_text(question)
    periods: dict[str, set[str]] = {}
    endpoints: set[str] = set()
    group = asks_for_full_group(question)
    issuers = COVERED_TICKERS if group else covered_tickers(question)
    filings = _group_filings(question) if group else set()
    urgency = asks_about_urgency(question)
    # Distinguish an uncited abstention from a draft whose citations all failed.
    if not issuers or (
        not answer.citations and (not answer.has_sufficient_evidence or answer.refusal_reason)
    ):
        return []
    if len(issuers) == 1 and not urgency:
        issuer = next(iter(issuers))
        topics = _breakdown_topics(question, issuer)
        span = _FILING_SPAN.search(question)
        if span and re.search(
            r"\b(?:describ\w*|disclos\w*|wording|language)\b", question, re.IGNORECASE
        ):
            disclosures = _requested_topics(question, _DISCLOSURES.get(issuer, {}))
            if disclosures:
                topics = disclosures
                filings = {int(year) for year in span.groups()}
        if not topics:
            return []
        if not filings and (span or re.search(r"\btrends?\b", question, re.IGNORECASE)):
            periods = {name: set() for name in topics}
            if span:
                endpoints = set(span.groups())
    else:
        topics = {
            name: pattern
            for name, pattern in _TOPICS.items()
            if pattern.search(question)
        }
    citations = answer.citations if verified is None else verified
    by_label = {c.citation_label: c for c in citations}
    analysis = requested_analysis(question)
    measures = requested_measures(question) if periods else {}
    measure_periods = {
        metric: {name: set() for name in topics} for metric in measures
    }
    covered = {issuer: set() for issuer in issuers}
    years = {issuer: set() for issuer in issuers}
    for part, unanswered, named in _comparison_parts(answer.answer, set(by_label)):
        local_sources = {}
        # Read markers from the original text before normalizing measure names.
        markers = inline_markers(part)
        part = _comparison_text(part)
        for marker in markers:
            citation = by_label.get(marker)
            if not citation or citation.ticker.upper() not in issuers:
                continue
            if (
                not group
                and filings
                and not min(filings) <= citation.fiscal_year <= max(filings)
            ):
                continue
            issuer = citation.ticker.upper()
            # An extra marker cannot supply a comparison the sentence never makes.
            if named and issuer not in named:
                statement = re.sub(_LABEL, "", part).strip()
                if not (len(markers) == 1 and licensing_counterparty(statement)):
                    continue
            if urgency:
                years[issuer].add(citation.fiscal_year)
            # The cited years remain observable even without a trend conclusion.
            if unanswered:
                continue
            excerpt = _comparison_text(citation.snippet)
            if urgency and relevant_supplier_pair(question, part, excerpt):
                local_sources.setdefault(issuer, []).append(citation)
            seen = covered[issuer]
            seen.add("filing evidence")
            matches = {
                name
                for name, pattern in topics.items()
                if pattern.search(part) and pattern.search(excerpt)
            }
            if "Data Center" in topics and "Data Center" not in matches:
                # Other divisions can disclose the same risks in the same filing.
                matches.clear()
            seen.update(matches)
            if analysis and (not filings or citation.fiscal_year in filings):
                tags = analysis_tags(part, excerpt)
                if not matches:
                    tags.discard("largest contributor to the mix shift")
                seen.update(tags)
            if periods and matches:
                # A later filing may contain several historical comparison columns.
                source_years = set(PERIOD.findall(excerpt))
                if not source_years:
                    source_years.add(str(citation.fiscal_year))
                claimed = PERIOD.findall(part)
                supported = source_years.intersection(claimed)
                for name in matches:
                    periods[name].update(supported)
                for metric in supported_measures(measures, part, excerpt):
                    for name in matches:
                        measure_periods[metric][name].update(supported)
            if citation.fiscal_year in filings and (group or matches):
                seen.add(f"FY{citation.fiscal_year} filing evidence")
        if urgency and _is_trend(part):
            for issuer, sources in local_sources.items():
                if _supports_trend(part, sources):
                    covered[issuer].add("urgency comparison")
    required = set(topics) | {f"FY{year} filing evidence" for year in filings}
    if periods:
        issuer = next(iter(issuers))
        gaps = _period_gaps(periods, endpoints)
        if not gaps:
            for metric, supported in measure_periods.items():
                gaps.update(f"{gap} {metric}" for gap in _period_gaps(supported, endpoints))
            gaps.update(analysis - covered[issuer])
        return [f"{issuer} ({', '.join(sorted(gaps))})"] if gaps else []
    elif urgency:
        required.update({"two filing years", "urgency comparison"})
        for issuer, filing_years in years.items():
            if len(filing_years) >= 2:
                covered[issuer].add("two filing years")
    elif not required:
        required.add("filing evidence")
    # Give the model the missing primary facts before asking for interpretation.
    if all(required <= seen for seen in covered.values()):
        required.update(analysis)
    return [
        f"{issuer} ({', '.join(sorted(required - covered[issuer]))})"
        for issuer in sorted(issuers)
        if required - covered[issuer]
    ]


_CLOUD_BUSINESSES = {
    "AMZN": r"AWS|Amazon Web Services",
    "MSFT": r"Microsoft Cloud",
    "GOOGL": r"Google Cloud",
}


_CLOUD_METRICS = {
    "revenue": (
        r"(?:net )?(?:revenues?|sales) "
        r"(?:(?:was|were|of|totaled|reached) |(?:grew|increased|decreased|declined) "
        r"(?:by )?(?:\d[\d,.]*%|\$[\d,.]+ (?:million|billion)) to )?\$\s*\d"
    ),
    "growth": (
        r"(?:(?:net )?(?:revenues?|sales) )?"
        r"(?:grew|increased|decreased|declined|growth)(?: by| of| was)? (?:\$\s*\d|\d[\d,.]*%)"
    ),
}


def _cloud_gaps(
    question: str, answer: GroundedAnswer, citations: list[CitationItem]
) -> list[str]:
    businesses = {
        ticker: rf"\b(?:{pattern})\b"
        for ticker, pattern in _CLOUD_BUSINESSES.items()
        if re.search(rf"\b(?:{pattern})\b", question, re.IGNORECASE)
    }
    if len(businesses) < 2 or not re.search(
        r"\b(?:(?:revenues?|sales)\s*(?:and|&|,)\s*growth|growth\s*(?:and|&|,)\s*(?:revenues?|sales))\b",
        question,
        re.IGNORECASE,
    ):
        return []
    from app.grounding.evidence import inline_markers

    labels = {c.citation_label: c for c in citations}
    missing = {ticker: {"revenue", "growth"} for ticker in businesses}
    for part, unanswered, _ in _comparison_parts(answer.answer, set(labels)):
        if unanswered:
            continue
        for marker in inline_markers(part) & labels.keys():
            source = labels[marker]
            ticker = source.ticker.upper()
            if ticker not in businesses:
                continue
            for metric, pattern in _CLOUD_METRICS.items():
                expression = businesses[ticker] + r"(?:['’]s)?\s+" + pattern
                if all(
                    re.search(expression, text, re.IGNORECASE)
                    for text in (part, source.snippet)
                ):
                    missing[ticker].discard(metric)
    return [
        f"{ticker} cloud {metric}"
        for ticker, metrics in missing.items()
        for metric in sorted(metrics)
    ]


def answer_gaps(
    question: str, answer: GroundedAnswer, *, verified: list[CitationItem] | None = None,
    passages: list[RetrievedPassage] | None = None,
) -> list[str]:
    """Check comparison scope and causal limits at every answer boundary."""
    from app.grounding.evidence import inline_markers

    gaps = comparison_gaps(question, answer, verified=verified)
    citations = answer.citations if verified is None else verified
    issuers = covered_tickers(question)
    if citations and len(issuers) == 1 and not asks_for_full_group(question):
        by_label = {c.citation_label: c for c in citations if c.ticker.upper() in issuers}
        pairs = (
            (_comparison_text(part), by_label[label])
            for part, unanswered, named in _comparison_parts(answer.answer, set(by_label))
            if not unanswered and (not named or named == issuers)
            for label in inline_markers(part) & by_label.keys()
        )
        # Surrounding years can disallow a fallback, never supply missing evidence.
        ambiguous = {
            p.chunk_id for p in passages or [] if len(set(PERIOD.findall(p.text))) > 1
        }
        gaps.extend(measure_gaps(question, pairs, ambiguous))
    if citations:
        gaps.extend(_cloud_gaps(question, answer, citations))
    if citations and asks_for_margin_proof(question):
        by_label = {c.citation_label: c for c in citations}
        evidence = (
            (part, by_label[label])
            for part, unanswered, _ in _comparison_parts(answer.answer, set(by_label))
            if not unanswered
            for label in inline_markers(part) & by_label.keys()
        )
        gaps.extend(margin_gaps(answer.answer, evidence))
    return gaps
