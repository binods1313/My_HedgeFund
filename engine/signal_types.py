"""Data-only signal objects shared by strategy evaluation and research."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from engine.indicators.structure import Sweep, SwingLeg
from engine.indicators.trend import EmaRibbon


@dataclass(frozen=True)
class Block:
    """One building block's verdict, with the reasoning retained."""

    name: str
    agrees: bool
    detail: str
    required: bool = True

    def line(self) -> str:
        mark = "AGREE" if self.agrees else "OPPOSE"
        return f"{self.name:<18} {mark:<7} {self.detail}"


@dataclass
class Signal:
    """A directional setup, or the reasons there is none."""

    symbol: str
    direction: Optional[str]
    blocks: list[Block] = field(default_factory=list)
    confidence: float = 0.0
    price: float = 0.0
    sweep: Optional[Sweep] = None
    leg: Optional[SwingLeg] = None
    ribbon: Optional[EmaRibbon] = None
    vwap_value: Optional[float] = None
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    stop_distance: Optional[float] = None
    reject_reason: Optional[str] = None

    @property
    def is_actionable(self) -> bool:
        return self.direction is not None

    @property
    def required_blocks(self) -> list[Block]:
        return [b for b in self.blocks if b.required]

    @property
    def conflicts(self) -> list[Block]:
        return [b for b in self.required_blocks if not b.agrees]

    def report(self) -> str:
        lines = [f"SIGNAL  {self.symbol}  "
                 f"direction={self.direction or 'NONE'}  "
                 f"confidence={self.confidence:.0%}  price={self.price}"]
        lines.append("-" * 78)
        for block in self.blocks:
            lines.append("  " + block.line())
        if self.conflicts:
            lines.append("-" * 78)
            lines.append("  CONFLICTS: " + ", ".join(
                b.name for b in self.conflicts))
        lines.append("-" * 78)
        return "\n".join(lines)
