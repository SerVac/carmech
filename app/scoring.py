"""Приоритет заявки. Считает код, модель его не выбирает."""

from .config import SCORE_HIGH, SCORE_MEDIUM

HIGH_RISK = frozenset({"F01", "F02", "F03", "F06", "F14"})


def urgency(result: dict) -> str:
    score = result.get("anomaly_score") or 0.0
    if result.get("anomaly_type") in HIGH_RISK and score >= SCORE_HIGH:
        return "high"
    if score >= SCORE_MEDIUM:
        return "medium"
    return "low"
