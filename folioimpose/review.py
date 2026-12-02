"""Review/objection workflow aliases.

The canonical implementation lives in :mod:`folioimpose.objections` and the
lifecycle methods on :class:`folioimpose.job.Job`.  This module re-exports
the same domain objects under the review/ticket vocabulary used across the
workbench.
"""

from .objections import (
    CorrectionTicket,
    Dispute,
    FacePosition,
    Objection,
    PagePosition,
    Position,
    ProofTicket,
    ReviewTicket,
    SheetLocation,
    SheetPosition,
    find_placement,
    iter_placements,
    normalize_panel,
    normalize_side,
    parse_position_label,
    position_of_placement,
)

# Additional vocabulary aliases for the same ticket record.
Ticket = Objection
Review = Objection
ProofObjection = Objection
ObjectionTicket = Objection
ReviewNote = Objection
ReviewRecord = Objection

__all__ = [
    "Objection", "SheetPosition", "Position", "SheetLocation", "PagePosition", "FacePosition",
    "ProofTicket", "ReviewTicket", "CorrectionTicket",
    "Dispute", "Ticket", "Review", "ProofObjection", "ObjectionTicket",
    "ReviewNote", "ReviewRecord", "find_placement", "iter_placements",
    "normalize_panel", "normalize_side", "parse_position_label",
    "position_of_placement",
]
