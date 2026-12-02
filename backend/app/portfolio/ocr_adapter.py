from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass, field
from statistics import median
from threading import Lock
from typing import Literal, Protocol

from app.portfolio.statements import statement_kind_for_header


@dataclass(frozen=True)
class OCRBox:
    text: str
    x_min: float
    y_min: float
    x_max: float
    y_max: float
    confidence: float | None = None

    @property
    def center_x(self) -> float:
        return (self.x_min + self.x_max) / 2

    @property
    def center_y(self) -> float:
        return (self.y_min + self.y_max) / 2


@dataclass(frozen=True)
class OCRResult:
    status: Literal["OK", "UNAVAILABLE", "ERROR"]
    boxes: list[OCRBox] = field(default_factory=list)
    message: str | None = None


class OCRAdapter(Protocol):
    def recognize(self, image: bytes) -> OCRResult: ...


class RapidOCRAdapter:
    def __init__(self) -> None:
        self._engine = None
        self._lock = Lock()

    def recognize(self, image: bytes) -> OCRResult:
        with self._lock:
            try:
                if self._engine is None:
                    from rapidocr_onnxruntime import RapidOCR

                    self._engine = RapidOCR()
                detections, _ = self._engine(image)
            except ImportError:
                return OCRResult(
                    status="UNAVAILABLE",
                    message="当前未启用 OCR 引擎，可手工录入或导入 CSV/Excel。",
                )
            except Exception as exc:
                return OCRResult(status="ERROR", message=f"截图识别失败：{exc}")

        boxes = []
        for points, text, confidence in detections or []:
            xs, ys = zip(*points)
            boxes.append(OCRBox(text, min(xs), min(ys), max(xs), max(ys), float(confidence)))
        return OCRResult(status="OK", boxes=boxes)


def _vertical_overlap(box: OCRBox, row: list[OCRBox]) -> float:
    top = median(cell.y_min for cell in row)
    bottom = median(cell.y_max for cell in row)
    height = box.y_max - box.y_min
    row_height = bottom - top
    # A tall box may overlap adjacent rows without belonging to both of them.
    if abs(box.center_y - (top + bottom) / 2) > 0.6 * max(height, row_height):
        return 0
    overlap = min(bottom, box.y_max) - max(top, box.y_min)
    return overlap / min(height, row_height)


def reconstruct_rows_from_boxes(boxes: Sequence[OCRBox]) -> list[list[str]]:
    """Cluster visual rows, then align each cell to the detected header columns."""
    valid_boxes = [box for box in boxes if box.text.strip() and box.x_max > box.x_min and box.y_max > box.y_min]
    groups: list[list[OCRBox]] = []
    for box in sorted(valid_boxes, key=lambda box: (box.center_y, box.x_min, box.text)):
        if groups and _vertical_overlap(box, groups[-1]) >= 0.35:
            groups[-1].append(box)
        else:
            groups.append([box])

    for index, group in enumerate(groups):
        header = sorted(group, key=lambda box: box.center_x)
        labels = [box.text.strip() for box in header]
        if statement_kind_for_header(labels):
            break
    else:
        return []

    boundaries = [(left.center_x + right.center_x) / 2 for left, right in zip(header, header[1:])]
    rows = [labels]
    for group in groups[index + 1:]:
        columns: list[list[str]] = [[] for _ in header]
        for box in sorted(group, key=lambda box: box.x_min):
            columns[bisect_right(boundaries, box.center_x)].append(box.text.strip())
        rows.append([" ".join(column) for column in columns])
    return rows
