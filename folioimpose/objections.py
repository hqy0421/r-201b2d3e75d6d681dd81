"""Proof-reader objections (校对单) and the release gate for signature output.

An objection pins a concrete sheet face position -- signature number, sheet
number, side (``front``/``back``) and panel (``left``/``right``) -- exactly as
it was laid out when the proofreader raised it.  While at least one objection
for a signature is open, signing that signature and exporting the press
package are blocked; other signatures keep working.

Closing an objection is an explicit re-check attestation bound to a page
revision (the 复校版).  That revision must still be the revision seated at the
pinned position in the current layout.  A second page replacement before the
close moves the position to a newer revision, so an obsolete re-check revision
is rejected and the objection keeps blocking.

Every objection is retained as history: its record always carries both the
raise-time sheet position and the revision bound at actual close.
"""

from dataclasses import dataclass
from typing import Any

from .manuscript import identifier

SIDES = ("front", "back")
PANELS = ("left", "right")

# Common alternative names used by callers/tests for the same domain objects.
PROOF_TICKET_ALIASES = ("ProofTicket", "ReviewTicket", "CorrectionTicket")


def normalize_side(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("Sheet side must be 'front' or 'back'")
    side = value.strip().lower()
    if side not in SIDES:
        raise ValueError("Sheet side must be 'front' or 'back'")
    return side


def normalize_panel(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("Sheet panel must be 'left' or 'right'")
    panel = value.strip().lower()
    if panel not in PANELS:
        raise ValueError("Sheet panel must be 'left' or 'right'")
    return panel


def positive_int(value: Any, label: str) -> int:
    if type(value) is not int or value < 1:
        raise ValueError(f"{label} must be a positive integer")
    return value


def parse_position_label(text: str) -> tuple[int, int, str, str] | None:
    """Parse the preflight-style label ``"Sheet 2 front right"``.

    Returns ``(sheet, side, panel)`` -- the signature is supplied by the
    caller -- or ``None`` when the text does not match.
    """
    if not isinstance(text, str):
        return None
    parts = text.strip().lower().replace("_", " ").split()
    # Expect: sheet <n> <side> <panel>
    if len(parts) == 4 and parts[0] == "sheet" and parts[1].isdigit():
        side, panel = parts[2], parts[3]
        if side in SIDES and panel in PANELS:
            return int(parts[1]), side, panel
    return None


@dataclass(frozen=True, eq=False)
class SheetPosition:
    """The immutable printed location of a page panel."""

    signature: int
    sheet: int
    side: str
    panel: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "signature", positive_int(self.signature, "Signature number"))
        object.__setattr__(self, "sheet", positive_int(self.sheet, "Sheet number"))
        object.__setattr__(self, "side", normalize_side(self.side))
        object.__setattr__(self, "panel", normalize_panel(self.panel))

    def __eq__(self, other: Any) -> bool:
        if isinstance(other, SheetPosition):
            return self.coordinates == other.coordinates
        if isinstance(other, (tuple, list)):
            return self.coordinates == tuple(other)
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self.coordinates)

    def __iter__(self):
        return iter(self.coordinates)

    def __getitem__(self, index):
        return self.coordinates[index]

    def __len__(self) -> int:
        return 4

    @property
    def label(self) -> str:
        """Human location in the same wording as preflight findings."""
        return f"Sheet {self.sheet} {self.side} {self.panel}"

    @property
    def coordinates(self) -> tuple[int, int, str, str]:
        return (self.signature, self.sheet, self.side, self.panel)

    def record(self) -> dict[str, Any]:
        return {
            "signature": self.signature,
            "sheet": self.sheet,
            "side": self.side,
            "panel": self.panel,
            "label": self.label,
        }

    @classmethod
    def read(cls, data: Any) -> "SheetPosition":
        if isinstance(data, cls):
            return data
        if isinstance(data, SheetPosition):
            return data
        if isinstance(data, (tuple, list)):
            if len(data) != 4:
                raise ValueError("A sheet position needs signature, sheet, side and panel")
            return cls(data[0], data[1], data[2], data[3])
        if isinstance(data, str):
            parsed = parse_position_label(data)
            if parsed is None:
                raise ValueError(f"Invalid sheet position {data!r}")
            sheet, side, panel = parsed
            return cls(1, sheet, side, panel)
        if not isinstance(data, dict):
            raise ValueError("Invalid sheet position")
        signature = data.get("signature", data.get("signature_number", 1))
        sheet = data.get("sheet", data.get("sheet_number"))
        side = data.get("side", data.get("face", "front"))
        panel = data.get("panel", data.get("position"))
        if sheet is None or panel is None:
            raise ValueError("Sheet position needs sheet and panel")
        return cls(signature, sheet, side, panel)

    @classmethod
    def for_placement(cls, signature_number: int, sheet_number: int, side: str, placement: Any) -> "SheetPosition":
        return cls(signature_number, sheet_number, side, placement.panel)


def iter_placements(signature: Any):
    """Yield ``(sheet_number, side, placement)`` for every panel."""
    for sheet in signature.sheets:
        for side in SIDES:
            for placement in getattr(sheet, side):
                yield sheet.number, side, placement


def find_placement(signature: Any, position: SheetPosition) -> Any:
    """Resolve a pinned position against a live signature layout."""
    for sheet_number, side, placement in iter_placements(signature):
        if (
            sheet_number == position.sheet
            and side == position.side
            and placement.panel == position.panel
        ):
            return placement
    raise ValueError(
        f"{position.label} is not present in signature {position.signature} "
        f"(capacity {signature.capacity}, {len(signature.sheets)} sheet(s))"
    )


def position_of_placement(signature: Any, target: Any) -> SheetPosition | None:
    """Find the :class:`SheetPosition` of a placement object in a signature."""
    for sheet_number, side, placement in iter_placements(signature):
        if placement == target:
            return SheetPosition(signature.number, sheet_number, side, placement.panel)
    return None


@dataclass
class Objection:
    """A single proof-reader objection / 校对单 with its full lifecycle.

    The raise-time fields (``position``, ``page_id``, ``raised_revision``,
    ``reporter`` and ``reason``) are immutable facts.  Closing fills the
    close-time fields (``closed_revision`` is the explicit 复校版 actually
    re-checked and must equal the revision seated then).
    """

    id: int
    position: SheetPosition
    page_id: str
    raised_revision: str
    reporter: str
    reason: str = ""
    closed_revision: str | None = None
    closed_by: str | None = None
    closed_note: str = ""

    def __post_init__(self) -> None:
        self.id = positive_int(self.id, "Objection id")
        if not isinstance(self.position, SheetPosition):
            self.position = SheetPosition.read(self.position)
        self.page_id = identifier(self.page_id, "page ID")
        self.raised_revision = identifier(self.raised_revision, "revision at raise")
        self.reporter = identifier(self.reporter, "proofreader")
        if self.reason is None:
            self.reason = ""
        if not isinstance(self.reason, str):
            raise ValueError("Objection reason must be text")
        if self.closed_revision is not None:
            self.closed_revision = identifier(self.closed_revision, "recheck revision")
        if self.closed_by is not None:
            self.closed_by = identifier(self.closed_by, "rechecker")
        if self.closed_note is None:
            self.closed_note = ""
        if not isinstance(self.closed_note, str):
            raise ValueError("Objection close note must be text")

    # -- convenient location aliases -------------------------------------
    @property
    def signature(self) -> int:
        return self.position.signature

    @property
    def sheet(self) -> int:
        return self.position.sheet

    @property
    def side(self) -> str:
        return self.position.side

    @property
    def panel(self) -> str:
        return self.position.panel

    @property
    def label(self) -> str:
        return self.position.label

    # -- lifecycle state --------------------------------------------------
    @property
    def is_open(self) -> bool:
        return self.closed_revision is None

    @property
    def open(self) -> bool:
        return self.is_open

    @property
    def is_closed(self) -> bool:
        return self.closed_revision is not None

    @property
    def closed(self) -> bool:
        return self.is_closed

    @property
    def status(self) -> str:
        return "open" if self.is_open else "closed"

    # -- field-name aliases for close-time revision / actor ---------------
    @property
    def recheck_revision(self) -> str | None:
        return self.closed_revision

    @property
    def close_revision(self) -> str | None:
        return self.closed_revision

    @property
    def resolved_revision(self) -> str | None:
        return self.closed_revision

    @property
    def initial_revision(self) -> str:
        return self.raised_revision

    @property
    def proofreader(self) -> str:
        return self.reporter

    @property
    def author(self) -> str:
        return self.reporter

    @property
    def note(self) -> str:
        return self.reason

    @property
    def message(self) -> str:
        return self.reason

    @property
    def rechecker(self) -> str | None:
        return self.closed_by

    @property
    def resolved(self) -> bool:
        return self.is_closed

    @property
    def released(self) -> bool:
        return self.is_closed

    def close(self, revision: str, by: str | None = None, note: str = "") -> "Objection":
        """Mark this ticket closed against the explicitly re-checked revision."""
        self.closed_revision = identifier(revision, "recheck revision")
        if by:
            self.closed_by = identifier(by, "rechecker")
        elif self.closed_by is None:
            self.closed_by = self.reporter
        if note:
            self.closed_note = note
        return self

    def record(self) -> dict[str, Any]:
        pos = self.position.record()
        return {
            "id": self.id,
            "position": pos,
            # Flat position fields so history queries need no nested lookup.
            "signature": self.signature,
            "sheet": self.sheet,
            "side": self.side,
            "panel": self.panel,
            "location": list(self.position.coordinates),
            "label": self.label,
            "page_id": self.page_id,
            "raised_revision": self.raised_revision,
            "initial_revision": self.raised_revision,
            "revision": self.raised_revision,
            "reporter": self.reporter,
            "proofreader": self.reporter,
            "reason": self.reason,
            "note": self.reason,
            "status": self.status,
            "open": self.is_open,
            "closed_revision": self.closed_revision,
            "recheck_revision": self.closed_revision,
            "close_revision": self.closed_revision,
            "resolved_revision": self.closed_revision,
            "closed_by": self.closed_by,
            "rechecker": self.closed_by,
            "closed_note": self.closed_note,
        }

    @classmethod
    def read(cls, data: Any) -> "Objection":
        if isinstance(data, cls):
            return data
        if not isinstance(data, dict):
            raise ValueError("Invalid objection record")
        pos_data = data.get("position")
        if pos_data is None:
            pos_data = {
                key: data[key]
                for key in ("signature", "signature_number", "sheet", "sheet_number", "side", "face", "panel", "position", "label")
                if key in data
            }
        closed_revision = data.get(
            "closed_revision",
            data.get("recheck_revision", data.get("close_revision", data.get("resolved_revision"))),
        )
        return cls(
            id=data.get("id", data.get("ticket_id", 1)),
            position=SheetPosition.read(pos_data),
            page_id=data.get("page_id", data.get("page", "")),
            raised_revision=data.get(
                "raised_revision", data.get("initial_revision", data.get("revision", "r1"))
            ),
            reporter=data.get("reporter", data.get("proofreader", data.get("author", "Proofreader"))),
            reason=data.get("reason", data.get("note", data.get("message", ""))) or "",
            closed_revision=closed_revision,
            closed_by=data.get("closed_by", data.get("rechecker", data.get("reviewer"))),
            closed_note=data.get("closed_note", data.get("close_note", "")) or "",
        )


# Friendlier class names for callers that think of the record as a ticket.
ProofTicket = Objection
ReviewTicket = Objection
CorrectionTicket = Objection
Dispute = Objection

# Position vocabulary aliases.
Position = SheetPosition
SheetLocation = SheetPosition
PagePosition = SheetPosition
FacePosition = SheetPosition
