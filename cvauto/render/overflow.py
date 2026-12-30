from dataclasses import dataclass


@dataclass(frozen=True)
class Layout:
    pages: int
    overflow_lines: float
    slack_lines: float
    used_lines: float


def measure_end(marker: dict, pages: int) -> Layout:
    # Convert the exact end position to units of the template's 12-point body line pitch.
    usable, pitch = marker['usable'], marker['line_pitch']
    excess = (marker['page'] - 1) * usable + marker['y'] - marker['bottom']
    return Layout(pages, max(0, excess) / pitch, max(0, -excess) / pitch, (usable + excess) / pitch)
