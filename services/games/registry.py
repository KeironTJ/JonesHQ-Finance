from dataclasses import dataclass, field
from typing import Callable, Optional

from models.games import GameSession


@dataclass
class GameInfo:
    key: str
    name: str
    description: str
    icon: str
    endpoint: str
    variants: list[tuple[str, str]]
    modes: list[tuple[str, str]]
    category: str = 'Puzzle'
    ranking: str = 'total'
    moves_label: str = 'moves'
    show_distribution: bool = False
    summary: Optional[Callable[[GameSession], str]] = None
    win_label: str = 'Wins'
    default_variant: Optional[str] = None
    status_labels: dict[str, str] = field(default_factory=dict)
    accent: str = ''
