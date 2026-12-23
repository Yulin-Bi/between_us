"""Relevance scoring for authorized ledger candidates. Age influences order only."""

import re

_QUERY_PUNCTUATION = " \t\r\n，,。！？!?；;"


def recall_topic(query: str) -> str:
    """Trim surrounding punctuation without stripping substantive query words."""
    return (query or "").strip(_QUERY_PUNCTUATION)


def recall_aliases(query: str, explicit_aliases: tuple[str, ...] = ()) -> tuple[str, tuple[str, ...]]:
    """Extract primary query and clean synonym aliases (supports structured array or legacy |)."""
    raw = (query or "").strip()
    extra: list[str] = []
    if "|" in raw:
        primary, _, rest = raw.partition("|")
        primary = primary.strip()
        extra.extend(part.strip() for part in rest.split("|", 4))
    else:
        primary = raw
    extra.extend(part.strip() for part in explicit_aliases if isinstance(part, str))

    def usable(phrase: str) -> bool:
        return 2 <= len(phrase) <= 32 and phrase.isprintable() and sum(ch.isalnum() for ch in phrase) >= 2

    primary_clean = primary.lower()
    seen: list[str] = []
    for phrase in extra:
        lowered = phrase.lower()
        if lowered and lowered != primary_clean and usable(lowered) and lowered not in seen:
            seen.append(lowered)
        if len(seen) >= 4:
            break
    return primary, tuple(seen)


def semantic_query(topic: str) -> bool:
    """Embed meaningful queries; skip only trivial punctuation or single-char noise."""
    compact = "".join(topic.split())
    return (
        (len(compact) >= 4 and sum(ch.isalnum() for ch in compact) >= 2)
        or bool(re.fullmatch(r"[\u3400-\u9fff]{2,3}", compact))
    )


def agreement_bonus(lexical: dict[str, float], semantic: dict[str, float]) -> dict[str, float]:
    """Bounded reciprocal-rank tie breaker. Never admit a row by fusion alone."""
    def ranks(scores: dict[str, float]) -> dict[float, int]:
        return {value: i for i, value in enumerate(sorted(set(scores.values()), reverse=True), 1)}

    both = lexical.keys() & semantic.keys()
    if not both:
        return {}
    words, meanings = ranks(lexical), ranks(semantic)
    return {k: 0.04 * (1 / (1 + words[lexical[k]]) + 1 / (1 + meanings[semantic[k]])) for k in both}


def semantic_threshold(embedding_model: str) -> float:
    """Raw cosine thresholds are specific to the embedding model."""
    return 0.65 if embedding_model.strip().lower() == "text-embedding-v3" else 0.48


def _query_terms(topic: str) -> set[str]:
    parts = topic.split()
    if not 2 <= len(parts) <= 5:
        return set()
    return {word for word in parts if re.fullmatch(r"[\u3400-\u9fff]{2,}", word)}


def lexical_relevance(query: str, content: str, overlap: float, *, has_vector: bool) -> float:
    """Score lexical match without silently dropping valid candidates."""
    if not 0.0 <= overlap <= 1.0:
        return 0.0
    score = 0.15 + 0.65 * overlap
    terms = _query_terms(query)
    if terms:
        matched = sum(term in content for term in terms)
        if matched and len(terms) > 1:
            return max(0.30, 0.15 + 0.65 * (overlap + matched / len(terms)) / 2)
        if matched:
            return max(0.30, score)
    if overlap >= (0.55 if has_vector else 0.28):
        return score
    phrase = query.strip().casefold()
    if len(phrase) >= 2 and phrase in content.casefold() and sum(ch.isalnum() for ch in phrase) >= 2:
        return max(0.30, score)
    return 0.0


def rank_score(relevance: float, decay: float) -> float:
    """Use recency to break close matches without disqualifying older records."""
    return relevance * (0.97 + 0.03 * decay)
