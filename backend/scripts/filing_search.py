"""Offline first-turn retrieval over complete, locally chunked filings."""

import math
import re
from collections import Counter
from itertools import pairwise

from app.chat.orchestrator import plan_retrieval

STOP = {
    "a",
    "an",
    "the",
    "and",
    "or",
    "of",
    "to",
    "in",
    "on",
    "at",
    "from",
    "by",
    "is",
    "has",
    "have",
    "had",
    "were",
    "was",
    "did",
    "does",
    "do",
    "about",
    "it",
    "its",
    "their",
    "for",
    "with",
    "as",
    "that",
    "are",
    "what",
    "how",
    "many",
    "much",
    "which",
    "give",
    "me",
    "show",
    "report",
    "reported",
    "reporting",
    "during",
    "according",
    "fiscal",
    "year",
    "end",
    "ended",
    "annual",
    "filing",
    "k",
    "form",
    "company",
    "apple",
    "amazon",
    "google",
    "alphabet",
    "microsoft",
    "nvidia",
    "aapl",
    "msft",
    "amzn",
    "googl",
    "nvda",
    "dollar",
    "million",
    "billion",
    "amount",
    "value",
    "thousand",
    "say",
    "said",
    "state",
    "disclose",
    "disclosed",
    "list",
    "between",
    "only",
    "there",
    "my",
    "per",
    "each",
    "under",
    "into",
    "those",
    "these",
    "out",
    "would",
    "could",
    "may",
    "can",
    "than",
    "will",
    "when",
    "where",
    "why",
    "who",
    "after",
    "before",
}
NORMAL = {
    "earn": "earning",
    "earnings": "earning",
    "sales": "sale",
    "sold": "sale",
    "sell": "sale",
    "revenues": "revenue",
    "profits": "profit",
    "liabilities": "liability",
    "activities": "activity",
    "inventories": "inventory",
    "securities": "security",
    "countries": "country",
    "german": "germany",
    "repay": "repayment",
    "issued": "issue",
    "issuing": "issue",
    "recognized": "recognition",
    "recognize": "recognition",
    "risk": "risk",
    "costs": "cost",
    "paid": "payment",
    "pay": "payment",
    "payments": "payment",
    "grew": "growth",
    "purchased": "purchase",
    "buyback": "repurchase",
    "eps": "earning share",
    "apps": "application",
    "repurchased": "repurchase",
    "losses": "loss",
}
DATE = re.compile(r",\s*[^,=.;]{0,22}(?:,\s*)?(20\d\d)\s*=\s*([^.;]*\.?\d*%?)")
PROSE = re.compile(
    r"\b(risks?|could|why|policy|policies|describe|explain|what kind|what types?|how does|how did .+ (?:affect|recognize)|according to|threat|depend|challenges?|factors?|drivers?|warranty period)\b",
    re.IGNORECASE,
)


def words(text):
    result = []
    for w in re.findall("[a-z]{2,}", text.lower()):
        if w in STOP:
            continue
        if w in NORMAL:
            result.extend(NORMAL[w].split())
        else:
            result.append(
                w[:-1]
                if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is"))
                else w
            )
    return result


def prepare(row):
    text = row["chunk_text"]
    heading = words(" ".join(row["metadata"]["headings"]))
    tokens = words(text)
    lines = []
    for piece in re.split(r"\.\s+|\n", text):
        m = DATE.search(piece)
        if m and re.search(r"\d", piece[m.end(1) :]):
            label = words(piece[: m.start()])
            if label:
                lines.append((int(m[1]), tuple(label[-18:]), "%" in piece[m.end(1) :]))
    return tokens, heading, lines


class Filing:
    def __init__(self, rows):
        self.features = [prepare(row) for row in rows]
        counts = Counter(t for tokens, h, _ in self.features for t in set(tokens + h))
        self.idf = {
            t: 1 + math.log((1 + len(rows)) / (1 + n)) for t, n in counts.items()
        }

    def rank(self, query, year):
        query = re.sub(r"(?i)\boperating profit\b", "operating income", query)
        query = re.sub(r"(?i)\bgross profit\b", "gross profit margin", query)
        query = re.sub(r"(?i)\bbalance sheet\b", "assets liabilities", query)
        q = words(
            re.split(
                r"\b(?:excluding|exclude|instead of|rather than|before netting|not)\b",
                query.lower(),
            )[0]
        )
        growth = bool(
            re.search(
                r"\b(grow|growth|grew|increase|decrease|fall|decline|fell)\b",
                query,
                re.IGNORECASE,
            )
        )
        if growth:
            q.extend(["increase", "decrease"])
        weight = {t: self.idf[t] for t in q if t in self.idf}
        for t in (
            "consolidated",
            "balance",
            "hold",
            "business",
            "economic",
            "accounting",
            "attribute",
            "total",
            "end",
            "outstanding",
            "include",
            "including",
            "segment",
            "financial",
            "statement",
            "across",
            "generate",
            "book",
            "alone",
            "before",
            "basis",
            "exact",
            "presented",
        ):
            if t in weight:
                weight[t] *= 0.25
        if not weight:
            return []
        bigrams = set(pairwise(q))
        prose = bool(
            PROSE.search(query)
            or re.search(
                r"\b(?:what role|how could|which products|what .*? did .*?(?:identify|flag|associate)|growth|grow|increased|decreased|types?|impact|affect|reasons?|what does)\b",
                query,
                re.IGNORECASE,
            )
        )
        percent = bool(re.search("percent|%|rate", query.lower()))

        def overlap(seq):
            present = set(seq)
            return sum(w for t, w in weight.items() if t in present)

        def score(feature):
            tokens, head, lines = feature
            counts = Counter(tokens)
            base = sum(w * counts[t] / (counts[t] + 1.2) for t, w in weight.items())
            near = max(
                (overlap(tokens[i : i + 36]) for i in range(0, len(tokens), 18)),
                default=0,
            )
            phrase = len(bigrams.intersection(pairwise(tokens)))
            value = base + near + 0.55 * overlap(head) + 1.7 * phrase
            if growth:
                return value + 1.2 * overlap(
                    [t for t in tokens if t in {"increase", "decrease"}]
                )
            if prose:
                return value / (1 + min(len(lines) / 15, 1))
            hits = {}
            quality = 0.0
            for period, label, pct in lines:
                if period != year:
                    continue
                match = weight.keys() & set(label)
                precision = len(match) / len(set(label))
                scale = (1 if pct == percent else 0.4) * (0.45 + 0.55 * precision)
                for t in sorted(match):
                    hits[t] = max(hits.get(t, 0), weight[t] * scale)
                quality = max(
                    quality,
                    scale
                    * (overlap(label) + 2 * len(bigrams.intersection(pairwise(label)))),
                )
            return 0.65 * value + 2 * sum(hits.values()) + 3 * quality

        return sorted(
            ((score(f), i) for i, f in enumerate(self.features)), key=lambda x: -x[0]
        )


class LocalSearch:
    def __init__(self, corpus):
        self.corpus = corpus
        self.index = {}

    def search(self, question):
        route = plan_retrieval(question, [])
        if not route.is_filing:
            return []
        results = []
        for key, item in self.corpus.items():
            if route.ticker and item["doc"]["ticker"] != route.ticker:
                continue
            year = int(key[-4:])
            if route.fiscal_year and year != route.fiscal_year:
                continue
            if key not in self.index:
                self.index[key] = Filing(item["rows"])
            for score, i in self.index[key].rank(route.query, year)[:5]:
                results.append((score, key, i))
        return sorted(results, reverse=True)[:5]
