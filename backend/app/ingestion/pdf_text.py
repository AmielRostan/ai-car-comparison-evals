"""Extract only the text a reader can actually see on a PDF page.

Ordinary text extraction also returns text that is clipped away or painted over.
The Taos flyer contains complete superseded editions hidden that way, so their
trims and values would be mixed with the current ones.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from pdfminer.converter import PDFLayoutAnalyzer
from pdfminer.layout import LTChar, LTComponent, LTContainer, LTPage, LTRect
from pdfminer.pdfdocument import PDFDocument
from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
from pdfminer.pdfpage import PDFPage
from pdfminer.pdfparser import PDFParser
from pdfminer.utils import apply_matrix_pt, decode_text

Box = tuple[float, float, float, float]  # x0, y0, x1, y1 in PDF points, origin bottom left
EVERYTHING: Box = (float("-inf"), float("-inf"), float("inf"), float("inf"))
INVISIBLE_RENDER_MODES = {3, 7}


@dataclass(frozen=True)
class Char:
    text: str
    x0: float
    x1: float
    top: float  # distance from the top of the page to the text baseline box

    @property
    def x_mid(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass(frozen=True)
class PageText:
    number: int  # 1-based
    chars: tuple[Char, ...]
    hidden_char_count: int


@dataclass(frozen=True)
class PdfText:
    title: str
    pages: tuple[PageText, ...]


def _intersect(a: Box, b: Box) -> Box:
    return max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])


def _contains(box: Box, x: float, y: float) -> bool:
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


class _VisibilityDevice(PDFLayoutAnalyzer):
    """Records the active clip and the invisible flag on every painted object."""

    def __init__(self, manager: PDFResourceManager) -> None:
        super().__init__(manager, laparams=None)
        self.clip = EVERYTHING
        self.invisible_text = False
        self.pages: list[LTPage] = []

    def receive_layout(self, ltpage: LTPage) -> None:
        self.pages.append(ltpage)

    def _tag_new(self, start: int) -> None:
        for item in list(self.cur_item)[start:]:
            item.active_clip = self.clip
            item.invisible = self.invisible_text

    def render_char(self, *args, **kwargs) -> float:
        start = len(self.cur_item)
        advance = super().render_char(*args, **kwargs)
        self._tag_new(start)
        return advance

    def render_string(self, textstate, *args, **kwargs) -> None:
        self.invisible_text = textstate.render in INVISIBLE_RENDER_MODES
        super().render_string(textstate, *args, **kwargs)
        self.invisible_text = False

    def paint_path(self, *args, **kwargs) -> None:
        start = len(self.cur_item)
        super().paint_path(*args, **kwargs)
        self._tag_new(start)


class _ClippingInterpreter(PDFPageInterpreter):
    """pdfminer ignores clipping paths; this tracks their bounding boxes."""

    def get_current_state(self):
        return super().get_current_state(), self.device.clip

    def set_current_state(self, state) -> None:
        base, self.device.clip = state
        super().set_current_state(base)

    def do_W(self) -> None:
        points = [
            apply_matrix_pt(self.ctm, (segment[i], segment[i + 1]))
            for segment in self.curpath
            for i in range(1, len(segment), 2)
        ]
        if points:
            xs, ys = zip(*points, strict=True)
            box = (min(xs), min(ys), max(xs), max(ys))
            self.device.clip = _intersect(self.device.clip, box)

    do_W_a = do_W

    def render_contents(self, *args, **kwargs) -> None:
        outer = self.device.clip
        super().render_contents(*args, **kwargs)
        self.device.clip = outer


def _flatten(items: Iterable[LTComponent]) -> Iterable[LTComponent]:
    for item in items:
        if isinstance(item, LTContainer):
            yield from _flatten(item)
        else:
            yield item


def _read_page(number: int, page: LTPage) -> PageText:
    visible: list[Char] = []
    hidden = 0
    covers: list[Box] = []
    # Walk backwards through paint order: whatever was painted later is on top.
    for item in reversed(list(_flatten(page))):
        if isinstance(item, LTRect) and item.fill:
            covers.append(_intersect(item.bbox, item.active_clip))
        elif isinstance(item, LTChar):
            x, y = (item.x0 + item.x1) / 2, (item.y0 + item.y1) / 2
            shown = (
                not item.invisible
                and _contains(item.active_clip, x, y)
                and not any(_contains(cover, x, y) for cover in covers)
            )
            if shown:
                visible.append(Char(item.get_text(), item.x0, item.x1, page.height - item.y1))
            elif item.get_text().strip():
                hidden += 1
    return PageText(number, tuple(reversed(visible)), hidden)


def read_pdf(path: Path) -> PdfText:
    with path.open("rb") as file:
        document = PDFDocument(PDFParser(file))
        manager = PDFResourceManager()
        device = _VisibilityDevice(manager)
        interpreter = _ClippingInterpreter(manager, device)
        for page in PDFPage.create_pages(document):
            device.clip = EVERYTHING
            interpreter.process_page(page)
        info = document.info[0] if document.info else {}
        title = info.get("Title", b"")
    return PdfText(
        title=decode_text(title) if isinstance(title, bytes) else str(title),
        pages=tuple(_read_page(n, page) for n, page in enumerate(device.pages, start=1)),
    )
