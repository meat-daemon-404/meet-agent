"""Decision-Conflict / Contradiction Detector & Speaker Momentum / Sentiment Timeline (MeetAgent v0.4.0).

Zero external ML dependencies — uses deterministic bilingual (EN/ZH) heuristics so results
are reproducible in offline CI and GitHub Pages builds.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any

from .models import DecisionItem, IdeaItem, MeetingSession

SCHEMA_VERSION = "meet-agent/0.4-insights"

_CJK_CHAR_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_LATIN_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_.-]{1,}")
_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "will", "shall", "should",
        "would", "could", "have", "has", "had", "are", "was", "were", "been", "being",
        "into", "onto", "over", "under", "about", "after", "before", "between", "during",
        "our", "your", "their", "its", "they", "them", "we", "you", "all", "any", "not",
        "but", "can", "may", "might", "also", "then", "than", "just", "very", "more",
        "less", "today", "tomorrow", "next", "week", "quarter", "month", "year", "keep",
        "make", "take", "need", "use", "using", "team", "meeting", "decision", "plan",
    }
)

_POS_EN = (
    "agree", "agreed", "confirm", "confirmed", "approve", "approved", "great", "good",
    "love", "ship", "ready", "clear", "resolved", "done", "nice", "solid", "awesome",
    "support", "adopt", "enable", "pass", "passed", "green", "smooth", "thanks", "yes",
    "lgtm", "perfect", "helpful",
)
_NEG_EN = (
    "block", "blocked", "blocker", "risk", "risky", "concern", "concerned", "issue",
    "bug", "error", "fail", "failed", "failure", "overdue", "delay", "delayed", "conflict",
    "reject", "rejected", "disagree", "worried", "worry", "problem", "broken", "stuck",
    "drop", "cancel", "cancelled", "disable", "disabled", "cannot", "never", "halt",
    "regression", "crash", "slow", "unsafe",
)
_POS_ZH = (
    "同意", "确认", "赞成", "支持", "通过", "上线", "完成", "没问题", "很好", "不错",
    "清晰", "搞定", "批准", "采用", "启用", "可以", "好的", "顺利", "一致", "赞",
)
_NEG_ZH = (
    "担心", "风险", "阻塞", "延期", "冲突", "反对", "失败", "问题", "错误", "超期",
    "不行", "困难", "卡住", "取消", "拒绝", "禁用", "移除", "放弃", "隐患", "崩溃",
    "漏洞", "不赞成", "不同意", "不采用",
)
_QUESTION_EN_RE = re.compile(r"\b(?:who|what|when|where|why|how|should|could|would|can we|do we|is it)\b", re.I)
_QUESTION_ZH_RE = re.compile(r"(?:谁|什么|怎么|为何|为什么|是否|能否|能不能|吗|呢|\?)")

_AFFIRM_RE = re.compile(
    r"(?:\b(?:adopt|enable|allow|keep|ship|use|mandate|enforce|approve|require|default\s+to)\b|采用|上线|启用|开启|允许|保留|强制|默认使用|必须|批准)",
    re.I,
)
_NEGATE_RE = re.compile(
    r"(?:\b(?:reject|drop|disable|disallow|block|remove|deprecate|avoid|ban|forbid|skip|never|do\s+not|don't|won't|no\s+longer)\b|拒绝|取消|禁用|关闭|移除|废弃|放弃|禁止|不要|不采用|不启用|不允许|不上线|暂缓)",
    re.I,
)

_NUMERIC_UNIT_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(%|/min|per\s+minute|mins?|minutes?|hrs?|hours?|days?|weeks?|months?|ms|s|sec|seconds?|mb|gb|tb|kb|x|px|rpm|qps|分钟|小时|天|周|个月|毫秒|秒)",
    re.I,
)
_ISO_DATE_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
_QUARTER_RE = re.compile(r"\b(Q[1-4](?:\s*20\d{2})?)\b", re.I)
_ZH_DATE_RE = re.compile(r"(\d{1,2})月(\d{1,2})日")

_EXCLUSIVE_OPTION_GROUPS: tuple[tuple[str, tuple[tuple[str, re.Pattern[str]], ...]], ...] = (
    (
        "timezone",
        (
            ("utc", re.compile(r"\butc\b", re.I)),
            ("local", re.compile(r"(?:\blocal\s*(?:time|timezone|wall[- ]clock)\b|本地时区|本地时间)", re.I)),
        ),
    ),
    (
        "database",
        (
            ("sqlite", re.compile(r"\bsqlite\b", re.I)),
            ("postgres", re.compile(r"\b(?:postgres|postgresql)\b", re.I)),
            ("mysql", re.compile(r"\bmysql\b", re.I)),
            ("mongodb", re.compile(r"\bmongodb?\b", re.I)),
        ),
    ),
    (
        "api_style",
        (
            ("rest", re.compile(r"\brest(?:ful)?\b", re.I)),
            ("graphql", re.compile(r"\bgraphql\b", re.I)),
            ("grpc", re.compile(r"\bgrpc\b", re.I)),
        ),
    ),
    (
        "frontend_framework",
        (
            ("react", re.compile(r"\breact\b", re.I)),
            ("svelte", re.compile(r"\bsvelte\b", re.I)),
            ("vue", re.compile(r"\bvue\b", re.I)),
            ("angular", re.compile(r"\bangular\b", re.I)),
        ),
    ),
    (
        "storage_mode",
        (
            ("local-first", re.compile(r"(?:\blocal[- ]first\b|本地优先)", re.I)),
            ("cloud-only", re.compile(r"(?:\bcloud[- ]only\b|纯云端|仅云端)", re.I)),
        ),
    ),
    (
        "execution_mode",
        (
            ("sync", re.compile(r"(?:\bsynchronous\b|\bsync\b|同步执行)", re.I)),
            ("async", re.compile(r"(?:\basynchronous\b|\basync\b|异步执行)", re.I)),
        ),
    ),
    (
        "backend_lang",
        (
            ("python", re.compile(r"\bpython\b", re.I)),
            ("rust", re.compile(r"\brust\b", re.I)),
            ("golang", re.compile(r"\bgolang\b|\bgo\s+service\b", re.I)),
        ),
    ),
)

_UNIT_CANON: dict[str, str] = {
    "/min": "per_min",
    "per minute": "per_min",
    "min": "min",
    "mins": "min",
    "minute": "min",
    "minutes": "min",
    "分钟": "min",
    "hr": "hour",
    "hrs": "hour",
    "hour": "hour",
    "hours": "hour",
    "小时": "hour",
    "day": "day",
    "days": "day",
    "天": "day",
    "week": "week",
    "weeks": "week",
    "周": "week",
    "month": "month",
    "months": "month",
    "个月": "month",
    "ms": "ms",
    "毫秒": "ms",
    "s": "sec",
    "sec": "sec",
    "second": "sec",
    "seconds": "sec",
    "秒": "sec",
}


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _extract_topic_tokens(text: str) -> set[str]:
    low = (text or "").lower()
    tokens = {tok for tok in _LATIN_TOKEN_RE.findall(low) if tok not in _STOPWORDS and not tok.isdigit()}
    cjk_runs = re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]{2,}", low)
    for run in cjk_runs:
        if len(run) == 2:
            tokens.add(run)
        else:
            for i in range(len(run) - 1):
                tokens.add(run[i : i + 2])
    return tokens


def _canonical_unit(raw_unit: str) -> str:
    norm = " ".join(raw_unit.lower().split())
    return _UNIT_CANON.get(norm, norm)


def _extract_numerics(text: str) -> dict[str, set[float]]:
    out: dict[str, set[float]] = defaultdict(set)
    for num_s, unit_s in _NUMERIC_UNIT_RE.findall(text or ""):
        try:
            val = float(num_s)
        except ValueError:
            continue
        out[_canonical_unit(unit_s)].add(val)
    return dict(out)


def _extract_dates(text: str) -> set[str]:
    dates: set[str] = set()
    for d in _ISO_DATE_RE.findall(text or ""):
        dates.add(d)
    for q in _QUARTER_RE.findall(text or ""):
        dates.add(re.sub(r"\s+", "", q.upper()))
    for m, day in _ZH_DATE_RE.findall(text or ""):
        dates.add(f"{int(m):02d}-{int(day):02d}")
    return dates


def _extract_polarity(text: str) -> int:
    """Return +1 (affirmative), -1 (negative), or 0 (neutral/mixed)."""
    pos = bool(_AFFIRM_RE.search(text or ""))
    neg = bool(_NEGATE_RE.search(text or ""))
    if pos and not neg:
        return 1
    if neg and not pos:
        return -1
    if neg and pos:
        # Sentences like "do not enable X" carry explicit negation overriding the verb
        if re.search(r"(?:\b(?:do\s+not|don't|never|no\s+longer)\b|不要|不采用|不启用|不允许|禁止|取消|拒绝|禁用)", text or "", re.I):
            return -1
    return 0


def _extract_options(text: str) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for group, variants in _EXCLUSIVE_OPTION_GROUPS:
        hits = {name for name, rx in variants if rx.search(text or "")}
        if hits:
            found[group] = hits
    return found


def detect_decision_conflicts(
    decisions: list[DecisionItem],
    ideas: list[IdeaItem] | None = None,
    *,
    include_ideas: bool = True,
) -> dict[str, Any]:
    """Detect contradictions across finalized decisions (and optionally pending ideas)."""
    entries: list[dict[str, Any]] = []
    for dec in decisions:
        text = f"{dec.summary} {dec.evidence_quote}".strip()
        entries.append(
            {
                "id": dec.id,
                "source": "decision",
                "summary": dec.summary,
                "text": text,
                "tokens": _extract_topic_tokens(dec.summary),
                "polarity": _extract_polarity(dec.summary),
                "numerics": _extract_numerics(text),
                "dates": _extract_dates(dec.summary),
                "options": _extract_options(dec.summary),
            }
        )

    if include_ideas and ideas:
        for idea in ideas:
            if idea.status not in ("needs_confirmation", "exploring"):
                continue
            text = f"{idea.content} {idea.evidence_quote}".strip()
            entries.append(
                {
                    "id": idea.id,
                    "source": "idea",
                    "summary": idea.content,
                    "text": text,
                    "tokens": _extract_topic_tokens(idea.content),
                    "polarity": _extract_polarity(idea.content),
                    "numerics": _extract_numerics(text),
                    "dates": _extract_dates(idea.content),
                    "options": _extract_options(idea.content),
                }
            )

    conflicts: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str, str]] = set()
    cid = 0

    for i in range(len(entries)):
        for j in range(i + 1, len(entries)):
            a = entries[i]
            b = entries[j]
            # Never flag two tentative ideas against each other — require at least one finalized decision
            if a["source"] == "idea" and b["source"] == "idea":
                continue

            is_tension = a["source"] == "idea" or b["source"] == "idea"
            shared = sorted(a["tokens"] & b["tokens"])
            min_tok = max(1, min(len(a["tokens"]), len(b["tokens"])))
            overlap = len(shared) / min_tok if min_tok else 0.0
            related = len(shared) >= 2 or (len(shared) >= 1 and overlap >= 0.45)

            # 1. Exclusive option group conflict (e.g., SQLite vs Postgres, UTC vs local)
            for group in set(a["options"].keys()) & set(b["options"].keys()):
                opts_a = a["options"][group]
                opts_b = b["options"][group]
                if opts_a != opts_b and opts_a.isdisjoint(opts_b):
                    key = (a["id"], b["id"], f"option:{group}")
                    if key not in seen_keys:
                        seen_keys.add(key)
                        cid += 1
                        conflicts.append(
                            {
                                "id": f"cnf_{cid:03d}",
                                "kind": "idea_tension" if is_tension else "option",
                                "severity": "medium" if is_tension else "high",
                                "group": group,
                                "item_a_id": a["id"],
                                "item_a_source": a["source"],
                                "item_a_summary": a["summary"],
                                "item_b_id": b["id"],
                                "item_b_source": b["source"],
                                "item_b_summary": b["summary"],
                                "shared_topics": shared[:6],
                                "detail": (
                                    f"Exclusive {group} conflict: {sorted(opts_a)} vs {sorted(opts_b)}."
                                ),
                                "resolution_hint": f"Confirm one canonical {group} choice and supersede the other record.",
                            }
                        )

            if not related:
                continue

            # 2. Numeric / unit conflict on shared topic (e.g., 6/min vs 20/min)
            for unit in set(a["numerics"].keys()) & set(b["numerics"].keys()):
                va = a["numerics"][unit]
                vb = b["numerics"][unit]
                if va and vb and va.isdisjoint(vb):
                    key = (a["id"], b["id"], f"numeric:{unit}")
                    if key not in seen_keys:
                        seen_keys.add(key)
                        cid += 1
                        conflicts.append(
                            {
                                "id": f"cnf_{cid:03d}",
                                "kind": "idea_tension" if is_tension else "numeric",
                                "severity": "medium" if is_tension else "high",
                                "group": unit,
                                "item_a_id": a["id"],
                                "item_a_source": a["source"],
                                "item_a_summary": a["summary"],
                                "item_b_id": b["id"],
                                "item_b_source": b["source"],
                                "item_b_summary": b["summary"],
                                "shared_topics": shared[:6],
                                "detail": (
                                    f"Diverging '{unit}' values on shared topic: {sorted(va)} vs {sorted(vb)}."
                                ),
                                "resolution_hint": f"Reconcile the exact '{unit}' threshold with stakeholders.",
                            }
                        )

            # 3. Timeline / deadline conflict on shared topic
            if a["dates"] and b["dates"] and a["dates"].isdisjoint(b["dates"]):
                key = (a["id"], b["id"], "timeline")
                if key not in seen_keys:
                    seen_keys.add(key)
                    cid += 1
                    conflicts.append(
                        {
                            "id": f"cnf_{cid:03d}",
                            "kind": "idea_tension" if is_tension else "timeline",
                            "severity": "medium",
                            "group": "schedule",
                            "item_a_id": a["id"],
                            "item_a_source": a["source"],
                            "item_a_summary": a["summary"],
                            "item_b_id": b["id"],
                            "item_b_source": b["source"],
                            "item_b_summary": b["summary"],
                            "shared_topics": shared[:6],
                            "detail": (
                                f"Conflicting target dates: {sorted(a['dates'])} vs {sorted(b['dates'])}."
                            ),
                            "resolution_hint": "Pin a single delivery milestone date and update action items.",
                        }
                    )

            # 4. Polarity reversal (affirm vs negate on shared topic)
            if a["polarity"] != 0 and b["polarity"] != 0 and a["polarity"] == -b["polarity"]:
                key = (a["id"], b["id"], "polarity")
                if key not in seen_keys:
                    seen_keys.add(key)
                    cid += 1
                    conflicts.append(
                        {
                            "id": f"cnf_{cid:03d}",
                            "kind": "idea_tension" if is_tension else "polarity",
                            "severity": "medium" if is_tension else "high",
                            "group": "stance",
                            "item_a_id": a["id"],
                            "item_a_source": a["source"],
                            "item_a_summary": a["summary"],
                            "item_b_id": b["id"],
                            "item_b_source": b["source"],
                            "item_b_summary": b["summary"],
                            "shared_topics": shared[:6],
                            "detail": (
                                "Opposite affirmative vs negative stance detected on overlapping topic."
                            ),
                            "resolution_hint": "Request explicit human sign-off to mark the active decision.",
                        }
                    )

    high_count = sum(1 for c in conflicts if c["severity"] == "high")
    medium_count = sum(1 for c in conflicts if c["severity"] == "medium")
    if high_count > 0:
        status = "critical"
    elif medium_count > 0:
        status = "review_required"
    else:
        status = "clean"

    by_kind = Counter(c["kind"] for c in conflicts)
    return {
        "status": status,
        "decision_count": len(decisions),
        "idea_count": len(ideas or []) if include_ideas else 0,
        "conflict_count": len(conflicts),
        "high_severity_count": high_count,
        "medium_severity_count": medium_count,
        "by_kind": dict(by_kind),
        "conflicts": conflicts,
    }


def score_utterance_sentiment(text: str) -> dict[str, Any]:
    """Deterministically score a single bilingual utterance in [-1.0, 1.0]."""
    raw = (text or "").strip()
    if not raw:
        return {"score": 0.0, "label": "neutral", "pos_hits": 0, "neg_hits": 0, "is_question": False}

    low = raw.lower()
    words = re.findall(r"[a-z]+(?:\s+[a-z]+)?", low)
    single_words = set(re.findall(r"[a-z']+", low))

    pos_hits = sum(1 for w in _POS_EN if w in single_words) + sum(1 for p in _POS_ZH if p in raw)
    neg_hits = sum(1 for w in _NEG_EN if w in single_words) + sum(1 for n in _NEG_ZH if n in raw)
    if "can we" in words:
        pos_hits += 0

    # Basic English negation flip when "not"/"no" precedes a positive word
    if re.search(r"\b(?:not|no|never|isn't|aren't|won't|can't)\s+(?:good|great|ready|clear|approved|safe|working)\b", low):
        pos_hits = max(0, pos_hits - 1)
        neg_hits += 1

    # Chinese "没问题" is strongly positive; prevent "问题" from double-counting as negative
    if "没问题" in raw and neg_hits > 0:
        neg_hits = max(0, neg_hits - raw.count("没问题"))

    total = pos_hits + neg_hits
    if total == 0:
        score = 0.0
    else:
        score = max(-1.0, min(1.0, (pos_hits - neg_hits) / max(2.0, float(total))))

    if score >= 0.2:
        label = "positive"
    elif score <= -0.2:
        label = "negative"
    else:
        label = "neutral"

    is_question = bool(raw.endswith(("?", "？")) or _QUESTION_EN_RE.search(low) or _QUESTION_ZH_RE.search(raw))
    return {
        "score": round(score, 3),
        "label": label,
        "pos_hits": pos_hits,
        "neg_hits": neg_hits,
        "is_question": is_question,
    }


def _utterance_units(text: str) -> int:
    s = (text or "").strip()
    if not s:
        return 0
    cjk = len(_CJK_CHAR_RE.findall(s))
    latin = len(re.findall(r"[A-Za-z0-9_'-]+", _CJK_CHAR_RE.sub(" ", s)))
    return cjk + latin


def compute_speaker_momentum_timeline(
    session: MeetingSession,
    *,
    bucket_count: int = 5,
) -> dict[str, Any]:
    """Compute per-turn sentiment, rolling conversation momentum, and speaker trends."""
    segs = list(session.transcript or [])
    if not segs:
        return {
            "overall": {
                "total_segments": 0,
                "avg_sentiment": 0.0,
                "sentiment_shift": 0.0,
                "dominant_mood": "neutral",
                "question_count": 0,
                "question_rate": 0.0,
                "handoff_count": 0,
                "peak_momentum": 0.0,
                "peak_momentum_seq": None,
                "peak_momentum_speaker": None,
            },
            "timeline": [],
            "buckets": [],
            "per_speaker": [],
        }

    base_ts = _ensure_utc(session.started_at)
    ordered = sorted(segs, key=lambda s: _ensure_utc(s.timestamp))

    timeline: list[dict[str, Any]] = []
    speaker_scores: dict[str, list[float]] = defaultdict(list)
    speaker_pos: Counter[str] = Counter()
    speaker_neg: Counter[str] = Counter()
    speaker_q: Counter[str] = Counter()
    speaker_handoffs: Counter[str] = Counter()

    prev_speaker: str | None = None
    prev_ts: datetime | None = None
    rolling_scores: list[float] = []
    handoff_count = 0
    total_questions = 0
    peak_momentum = -1.0
    peak_seq: int | None = None
    peak_speaker: str | None = None

    for seq, seg in enumerate(ordered, 1):
        ts = _ensure_utc(seg.timestamp)
        offset_s = round(max(0.0, (ts - base_ts).total_seconds()), 1)
        turn_delta_s = round(max(0.0, (ts - prev_ts).total_seconds()), 1) if prev_ts is not None else 0.0
        speaker = (seg.speaker or "Unknown").strip() or "Unknown"

        sent = score_utterance_sentiment(seg.text)
        units = _utterance_units(seg.text)
        is_handoff = prev_speaker is not None and prev_speaker != speaker
        if is_handoff:
            handoff_count += 1
            speaker_handoffs[speaker] += 1

        # Momentum blends turn energy (length), conversational pace, handoff boost, and sentiment bias
        pace_factor = 1.0 if turn_delta_s <= 0 else max(0.35, min(1.25, 45.0 / max(15.0, turn_delta_s)))
        energy = min(1.0, units / 40.0)
        handoff_boost = 0.12 if is_handoff else 0.0
        raw_momentum = (0.35 + 0.35 * energy + 0.2 * sent["score"] + handoff_boost) * pace_factor
        momentum = round(max(0.0, min(1.0, raw_momentum)), 3)

        rolling_scores.append(sent["score"])
        rolling_window = rolling_scores[-3:]
        rolling_sentiment = round(sum(rolling_window) / len(rolling_window), 3)

        speaker_scores[speaker].append(sent["score"])
        if sent["label"] == "positive":
            speaker_pos[speaker] += 1
        elif sent["label"] == "negative":
            speaker_neg[speaker] += 1
        if sent["is_question"]:
            speaker_q[speaker] += 1
            total_questions += 1

        if momentum > peak_momentum:
            peak_momentum = momentum
            peak_seq = seq
            peak_speaker = speaker

        timeline.append(
            {
                "seq": seq,
                "ts": ts.isoformat(),
                "offset_s": offset_s,
                "turn_delta_s": turn_delta_s,
                "speaker": speaker,
                "units": units,
                "sentiment_score": sent["score"],
                "sentiment_label": sent["label"],
                "rolling_sentiment": rolling_sentiment,
                "is_question": sent["is_question"],
                "is_handoff": is_handoff,
                "momentum": momentum,
                "preview": (seg.text or "")[:72],
            }
        )
        prev_speaker = speaker
        prev_ts = ts

    all_scores = [p["sentiment_score"] for p in timeline]
    avg_sent = round(sum(all_scores) / len(all_scores), 3)
    if len(all_scores) >= 2:
        half = max(1, len(all_scores) // 2)
        first_avg = sum(all_scores[:half]) / half
        last_avg = sum(all_scores[-half:]) / half
        shift = round(last_avg - first_avg, 3)
    else:
        shift = 0.0

    if avg_sent >= 0.15:
        mood = "constructive"
    elif avg_sent <= -0.15:
        mood = "tense"
    else:
        mood = "neutral"

    per_speaker: list[dict[str, Any]] = []
    for sp in sorted(speaker_scores.keys(), key=lambda k: (-len(speaker_scores[k]), k)):
        vals = speaker_scores[sp]
        avg_sp = round(sum(vals) / len(vals), 3)
        if len(vals) >= 2:
            delta = vals[-1] - vals[0]
            trend = "rising" if delta >= 0.2 else ("cooling" if delta <= -0.2 else "steady")
        else:
            trend = "steady"
        per_speaker.append(
            {
                "speaker": sp,
                "segments": len(vals),
                "avg_sentiment": avg_sp,
                "sentiment_trend": trend,
                "positive_count": speaker_pos[sp],
                "negative_count": speaker_neg[sp],
                "question_count": speaker_q[sp],
                "handoffs_received": speaker_handoffs[sp],
            }
        )

    n_buckets = max(1, min(bucket_count, len(timeline)))
    span = max(1.0, timeline[-1]["offset_s"] - timeline[0]["offset_s"])
    start_off = timeline[0]["offset_s"]
    width = span / n_buckets
    bucket_rows: list[list[dict[str, Any]]] = [[] for _ in range(n_buckets)]
    for pt in timeline:
        idx = min(n_buckets - 1, int((pt["offset_s"] - start_off) / width))
        bucket_rows[idx].append(pt)

    buckets: list[dict[str, Any]] = []
    for i, rows in enumerate(bucket_rows):
        b_start = round(start_off + i * width, 1)
        b_end = round(start_off + (i + 1) * width, 1)
        if rows:
            b_sent = round(sum(r["sentiment_score"] for r in rows) / len(rows), 3)
            b_mom = round(sum(r["momentum"] for r in rows) / len(rows), 3)
            b_q = sum(1 for r in rows if r["is_question"])
        else:
            b_sent, b_mom, b_q = 0.0, 0.0, 0
        buckets.append(
            {
                "index": i + 1,
                "offset_start_s": b_start,
                "offset_end_s": b_end,
                "segments": len(rows),
                "avg_sentiment": b_sent,
                "avg_momentum": b_mom,
                "questions": b_q,
            }
        )

    return {
        "overall": {
            "total_segments": len(timeline),
            "avg_sentiment": avg_sent,
            "sentiment_shift": shift,
            "dominant_mood": mood,
            "question_count": total_questions,
            "question_rate": round(total_questions / len(timeline), 3),
            "handoff_count": handoff_count,
            "peak_momentum": round(max(0.0, peak_momentum), 3),
            "peak_momentum_seq": peak_seq,
            "peak_momentum_speaker": peak_speaker,
        },
        "timeline": timeline,
        "buckets": buckets,
        "per_speaker": per_speaker,
    }


def compute_meeting_insights(
    session: MeetingSession,
    *,
    include_ideas: bool = True,
    bucket_count: int = 5,
) -> dict[str, Any]:
    """Build combined decision-conflict report and speaker momentum/sentiment timeline."""
    conflicts = detect_decision_conflicts(
        session.memory.decisions,
        session.memory.ideas,
        include_ideas=include_ideas,
    )
    momentum = compute_speaker_momentum_timeline(session, bucket_count=bucket_count)
    return {
        "schema_version": SCHEMA_VERSION,
        "session_id": session.id,
        "meeting_title": session.meeting_title,
        "conflicts": conflicts,
        "momentum": momentum,
    }


def format_insights_markdown(report: dict[str, Any]) -> str:
    """Render meeting insights (contradictions + momentum timeline) as Markdown."""
    c = report["conflicts"]
    m = report["momentum"]
    ov = m["overall"]
    lines = [
        f"# Meeting Insights: {report['meeting_title']} (`{report['session_id']}`)",
        "",
        f"- **Conflict Status**: `{c['status'].upper()}` (`{c['conflict_count']}` total: `{c['high_severity_count']}` high, `{c['medium_severity_count']}` medium)",
        f"- **Dominant Mood**: `{ov['dominant_mood'].upper()}` (avg sentiment `{ov['avg_sentiment']:+.2f}`, shift `{ov['sentiment_shift']:+.2f}`)",
        f"- **Momentum**: peak `{ov['peak_momentum']:.2f}` (turn `#{ov['peak_momentum_seq']}` by `{ov['peak_momentum_speaker'] or '-'}`) | handoffs `{ov['handoff_count']}` | questions `{ov['question_count']}`",
        "",
        "## Decision Conflicts & Contradictions",
        "",
    ]
    if c["conflicts"]:
        lines.append("| ID | Severity | Kind | Detail | Item A | Item B |")
        lines.append("| :--- | :--- | :--- | :--- | :--- | :--- |")
        for item in c["conflicts"]:
            lines.append(
                f"| `{item['id']}` | `{item['severity'].upper()}` | `{item['kind']}` | "
                f"{item['detail']} | {item['item_a_summary']} | {item['item_b_summary']} |"
            )
    else:
        lines.append("_No decision contradictions detected._")

    lines.extend(["", "## Speaker Sentiment & Momentum", ""])
    if m["per_speaker"]:
        lines.append("| Speaker | Turns | Avg Sentiment | Trend | + / - | Questions | Handoffs |")
        lines.append("| :--- | ---: | ---: | :--- | :---: | ---: | ---: |")
        for sp in m["per_speaker"]:
            lines.append(
                f"| {sp['speaker']} | {sp['segments']} | {sp['avg_sentiment']:+.2f} | "
                f"`{sp['sentiment_trend']}` | {sp['positive_count']}/{sp['negative_count']} | "
                f"{sp['question_count']} | {sp['handoffs_received']} |"
            )
    else:
        lines.append("_No transcript turns recorded._")
    return "\n".join(lines) + "\n"
