from __future__ import annotations

from math import sqrt
from typing import Any, Protocol

import numpy as np


class DatasetRepository(Protocol):
    def load(self, dataset_id: str, version: str) -> list[dict[str, Any]]: ...


class PerformanceEvaluator:
    @staticmethod
    def rmse(actual: list[float], predicted: list[float]) -> float:
        return sqrt(sum((a - p) ** 2 for a, p in zip(actual, predicted, strict=True)) / len(actual))

    @staticmethod
    def mae(actual: list[float], predicted: list[float]) -> float:
        return sum(abs(a - p) for a, p in zip(actual, predicted, strict=True)) / len(actual)

    @staticmethod
    def mape(actual: list[float], predicted: list[float]) -> float:
        valid = [(a, p) for a, p in zip(actual, predicted, strict=True) if a != 0]
        return 100.0 * sum(abs((a - p) / a) for a, p in valid) / len(valid)

    @staticmethod
    def correlation(actual: list[float], predicted: list[float]) -> float:
        return float(np.corrcoef(actual, predicted)[0, 1])

    @staticmethod
    def rule_sequence_similarity(actual: list[str], predicted: list[str]) -> float:
        if not actual and not predicted:
            return 1.0
        matches = sum(a == p for a, p in zip(actual, predicted, strict=False))
        return matches / max(len(actual), len(predicted), 1)

    @staticmethod
    def control_smoothness(values: list[float]) -> float:
        if len(values) < 3:
            return 1.0
        second_diffs = [
            abs(values[i] - 2 * values[i - 1] + values[i - 2]) for i in range(2, len(values))
        ]
        return 1.0 / (1.0 + sum(second_diffs) / len(second_diffs))


class ModelValidationService:
    def __init__(self, datasets: DatasetRepository, evaluator: PerformanceEvaluator) -> None:
        self.datasets = datasets
        self.evaluator = evaluator
