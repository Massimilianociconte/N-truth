"""Validazione locale su casi di riferimento (bozze da aggiudicare, mai gold)."""

from ntruth.validation.expectations import (
    ExpectationResult,
    score_expectations,
    summarize,
)

__all__ = ["ExpectationResult", "score_expectations", "summarize"]
