"""Small statistics helpers shared by the analyses."""

from __future__ import annotations

from dataclasses import dataclass, field

AVERAGE_PLACEMENT = 4.5


@dataclass
class PlacementStats:
    n: int = 0
    total: float = 0.0
    top4: int = 0
    wins: int = 0
    _placements: list[int] = field(default_factory=list, repr=False)

    def add(self, placement: int) -> None:
        self.n += 1
        self.total += placement
        self.top4 += placement <= 4
        self.wins += placement == 1

    @property
    def avg(self) -> float:
        return self.total / self.n if self.n else AVERAGE_PLACEMENT

    def smoothed(self, prior_weight: float) -> float:
        """Average placement shrunk toward 4.5, so small samples don't look amazing by luck."""
        return (self.total + prior_weight * AVERAGE_PLACEMENT) / (self.n + prior_weight)

    def summary(self, prior_weight: float, total_boards: int | None = None) -> dict:
        out = {
            "games": self.n,
            "avg_placement": round(self.avg, 3),
            "score": round(self.smoothed(prior_weight), 3),
            "top4_rate": round(self.top4 / self.n, 4) if self.n else 0.0,
            "win_rate": round(self.wins / self.n, 4) if self.n else 0.0,
        }
        if total_boards:
            out["play_rate"] = round(self.n / total_boards, 4)
        return out


def cosine(a: dict[str, float], b: dict[str, float]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(v * b.get(k, 0.0) for k, v in a.items())
    na = sum(v * v for v in a.values()) ** 0.5
    nb = sum(v * v for v in b.values()) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


# Tier cut-offs on the smoothed average placement. Lower is better.
TIER_CUTOFFS = (("S", 4.05), ("A", 4.3), ("B", 4.5), ("C", 4.7))


def tier_for(score: float) -> str:
    for tier, cutoff in TIER_CUTOFFS:
        if score < cutoff:
            return tier
    return "D"
