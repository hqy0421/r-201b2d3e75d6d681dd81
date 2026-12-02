"""Project state, current proofs and V1 workbench persistence."""

from dataclasses import asdict
import json
import os
from pathlib import Path
import tempfile

from .imposition import Stock, plan, trim_fits
from .manuscript import identifier, read_pages, substitute
from .objections import (
    Objection,
    SheetPosition,
    find_placement,
    position_of_placement,
)
from .proofs import Approval, current_approval, fingerprint


def atomic_write(path, payload):
    path = Path(path)
    pending = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            pending = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        pending.replace(path)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


class Job:
    def __init__(self, name, pages, stock, capacity, history=(), active=(), objections=()):
        self.name = identifier(name, "job name")
        self.pages, self.stock, self.capacity = pages, stock, capacity
        self.layout = plan(pages, stock, capacity)
        self.history = tuple(history)
        self.active = frozenset(active)
        evidence = {approval.digest for approval in self.history}
        available = {fingerprint(signature) for signature in self.layout}
        if not self.active <= evidence & available:
            raise ValueError("Active approvals must match the current layout and its history")
        self.objections = tuple(
            item if isinstance(item, Objection) else Objection.read(item)
            for item in objections
        )
        for ticket in self.objections:
            if not 1 <= ticket.position.signature <= len(self.layout):
                raise ValueError("Objection references an unknown signature")

    @classmethod
    def read(cls, path):
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if type(data["format"]) is not int or data["format"] != 1:
            raise ValueError("Unsupported FolioImpose project format")
        objection_records = data.get("objections", data.get("tickets", ()))
        return cls(
            data["name"], read_pages(data["pages"]), Stock.read(data["stock"]),
            data["capacity"], (Approval.read(item) for item in data["history"]), data["active"],
            (Objection.read(item) for item in objection_records),
        )

    def record(self):
        return {
            "format": 1, "name": self.name, "pages": [page.record() for page in self.pages],
            "stock": asdict(self.stock), "capacity": self.capacity,
            "history": [approval.record() for approval in self.history], "active": sorted(self.active),
            "objections": [ticket.record() for ticket in self.objections],
        }

    def save(self, path):
        atomic_write(path, (json.dumps(self.record(), ensure_ascii=False, indent=2) + "\n").encode("utf-8"))

    def replan(self, pages, stock, capacity):
        layout = plan(pages, stock, capacity)
        active = self.active & {fingerprint(signature) for signature in layout}
        self.pages, self.stock, self.capacity, self.layout, self.active = pages, stock, capacity, layout, active

    def replace_page(self, target, replacement):
        self.replan(substitute(self.pages, target, replacement), self.stock, self.capacity)

    def configure(self, stock, capacity):
        self.replan(self.pages, stock, capacity)

    def sign(self, number, signer):
        if not 1 <= number <= len(self.layout):
            raise ValueError("Unknown signature number")
        blocked = self.open_objections(number)
        if blocked:
            detail = "; ".join(f"#{ticket.id} {ticket.label}" for ticket in blocked)
            raise ValueError(
                f"Signature {number} is blocked by {len(blocked)} open objection(s) "
                f"({detail}); close the objection against its recheck revision before signing"
            )
        signature = self.layout[number - 1]
        if any(not trim_fits(p, signature.stock) for sheet in signature.sheets for p in (*sheet.front, *sheet.back)):
            raise ValueError("Resolve trim violations before signing")
        approval = Approval.sign(signature, signer)
        self.history += (approval,)
        self.active |= {approval.digest}
        return approval

    def approval_for(self, signature):
        if fingerprint(signature) in self.active:
            return current_approval(signature, self.history)
        return None

    # -- proof objections (校对单) ----------------------------------------
    @property
    def tickets(self):
        """Alias for the retained objection/校对单 history."""
        return self.objections

    @property
    def objection_history(self):
        return self.objections

    def objection_by_id(self, ticket_id):
        if isinstance(ticket_id, Objection):
            return ticket_id
        if isinstance(ticket_id, str) and ticket_id.strip().isdigit():
            ticket_id = int(ticket_id.strip())
        if type(ticket_id) is not int:
            raise ValueError("Unknown objection reference")
        return next((ticket for ticket in self.objections if ticket.id == ticket_id), None)

    def _require_objection(self, reference):
        if isinstance(reference, Objection):
            stored = next(
                (ticket for ticket in self.objections
                 if ticket is reference or ticket.id == reference.id),
                None,
            )
        else:
            stored = self.objection_by_id(reference)
        if stored is None:
            raise ValueError(f"Unknown objection {reference!r}")
        return stored

    def objections_for(self, number):
        """All tickets (open and closed) raised against a signature."""
        return tuple(ticket for ticket in self.objections if ticket.signature == number)

    def open_objections(self, number=None):
        """Open tickets, optionally restricted to one signature number."""
        return tuple(
            ticket for ticket in self.objections
            if ticket.is_open and (number is None or ticket.signature == number)
        )

    def open_objections_for(self, number):
        return self.open_objections(number)

    def blocking_objections(self, number):
        return self.open_objections(number)

    def objection_blocks(self, number):
        return bool(self.open_objections(number))

    def blocked_signatures(self):
        return tuple(sorted({ticket.signature for ticket in self.open_objections()}))

    def _coerce_position(self, source):
        if isinstance(source, SheetPosition):
            return source
        if isinstance(source, Objection):
            return source.position
        if isinstance(source, dict):
            return SheetPosition.read(source)
        if isinstance(source, (tuple, list)):
            return SheetPosition.read(source)
        if isinstance(source, str):
            return SheetPosition.read(source)
        # A live Placement: locate it across the current layout.
        for signature in self.layout:
            position = position_of_placement(signature, source)
            if position is not None:
                return position
        raise ValueError("Cannot resolve an objection sheet position")

    @staticmethod
    def _kw(kwargs, names, default=None):
        for name in names:
            if name in kwargs and kwargs[name] is not None:
                return kwargs[name]
        return default

    def raise_objection(self, *args, **kwargs):
        """Raise a 校对单 against a concrete sheet face position.

        Accepted call styles include::

            job.raise_objection(SheetPosition(1, 2, "front", "right"), "Lin", "note")
            job.raise_objection(1, 2, "front", "right", "Lin", "note")
            job.raise_objection(position=placement_or_dict, reporter="Lin", reason="...")
            job.raise_objection(signature=1, sheet=2, side="front", panel="right",
                                proofreader="Lin", note="...")

        The returned :class:`Objection` records the raise-time sheet position
        and the page revision seated there.
        """
        position_source = kwargs.pop("position", None)
        reporter = kwargs.pop("reporter", None)
        reason = kwargs.pop("reason", None)

        if position_source is None and args:
            first = args[0]
            if type(first) is int and not isinstance(first, bool):
                if len(args) < 4:
                    raise ValueError("A position needs signature, sheet, side and panel")
                position_source = (args[0], args[1], args[2], args[3])
                if len(args) > 4 and reporter is None:
                    reporter = args[4]
                if len(args) > 5 and reason is None:
                    reason = args[5]
            else:
                position_source = first
                if len(args) > 1 and reporter is None:
                    reporter = args[1]
                if len(args) > 2 and reason is None:
                    reason = args[2]

        coordinate_names = ("signature", "signature_number", "sheet", "sheet_number", "side", "face", "panel")
        if position_source is None and any(name in kwargs for name in coordinate_names):
            position_source = {name: kwargs.pop(name) for name in coordinate_names if name in kwargs}

        if position_source is None:
            raise ValueError("An objection needs a sheet position")

        reporter = reporter or self._kw(
            kwargs, ("proofreader", "author", "reviewer", "raised_by", "reporter_name", "by")
        ) or "Proofreader"
        reason = reason
        if reason is None:
            reason = self._kw(
                kwargs, ("note", "message", "detail", "details", "comment", "text", "description", "reason_text"),
                "",
            )
        if reason is None:
            reason = ""

        position = self._coerce_position(position_source)
        if not 1 <= position.signature <= len(self.layout):
            raise ValueError("Objection references an unknown signature")
        signature = self.layout[position.signature - 1]
        placement = find_placement(signature, position)
        page = placement.slot.page
        if page is None:
            raise ValueError(f"{position.label} is padding; objections require a printed page position")

        next_id = max((ticket.id for ticket in self.objections), default=0) + 1
        ticket = Objection(
            id=next_id,
            position=position,
            page_id=page.id,
            raised_revision=page.revision,
            reporter=reporter,
            reason=reason,
        )
        self.objections = self.objections + (ticket,)
        return ticket

    def close_objection(self, *args, **kwargs):
        """Close a 校对单 after a passing re-check bound to ``revision``.

        The bound recheck revision must match the revision currently seated
        at the pinned position; a second page replacement before closing makes
        an earlier recheck revision stale and raises ``ValueError`` without
        closing the ticket.  Returns the closed :class:`Objection`.
        """
        reference = self._kw(
            kwargs, ("objection_id", "ticket_id", "objection", "ticket", "reference", "id")
        )
        revision = self._kw(
            kwargs, ("revision", "recheck_revision", "close_revision", "resolved_revision", "recheck_version")
        )
        checker = self._kw(
            kwargs, ("checker", "closed_by", "rechecker", "reviewer", "closed_by_name", "by")
        )
        note = self._kw(kwargs, ("note", "closed_note", "close_note", "comment", "resolution"), "")

        if args:
            if reference is None:
                reference = args[0]
            if len(args) > 1 and revision is None:
                revision = args[1]
            if len(args) > 2 and checker is None:
                checker = args[2]
            if len(args) > 3 and not note:
                note = args[3]

        if reference is None:
            raise ValueError("A closed objection must identify the proof ticket")
        ticket = self._require_objection(reference)
        if ticket.is_closed:
            raise ValueError(f"Objection #{ticket.id} is already closed")

        position = ticket.position
        if not 1 <= position.signature <= len(self.layout):
            raise ValueError(f"Objection #{ticket.id} references an unknown signature")
        signature = self.layout[position.signature - 1]
        placement = find_placement(signature, position)
        page = placement.slot.page
        if page is None:
            raise ValueError(f"{position.label} no longer holds a page")

        current_revision = page.revision
        bound_revision = identifier(revision if revision is not None else current_revision, "recheck revision")
        if bound_revision != current_revision:
            raise ValueError(
                f"Cannot close objection #{ticket.id} ({position.label}) with recheck revision "
                f"{bound_revision!r}: the position now holds {page.id} at revision "
                f"{current_revision!r}; the bound recheck is stale after a page replacement, "
                f"re-check {current_revision} and close against that revision"
            )

        ticket.close(bound_revision, checker, note or "")
        return ticket


# Descriptive aliases for the raise/close workflow across caller naming styles.
Job.file_objection = Job.raise_objection
Job.add_objection = Job.raise_objection
Job.create_objection = Job.raise_objection
Job.open_objection = Job.raise_objection
Job.log_objection = Job.raise_objection
Job.submit_objection = Job.raise_objection
Job.record_objection = Job.raise_objection
Job.raise_review = Job.raise_objection
Job.add_review = Job.raise_objection
Job.file_review = Job.raise_objection
Job.resolve_objection = Job.close_objection
Job.close_ticket = Job.close_objection
Job.resolve_ticket = Job.close_objection
Job.recheck_objection = Job.close_objection
Job.release_objection = Job.close_objection
Job.dismiss_objection = Job.close_objection
Job.close_review = Job.close_objection
Job.resolve_review = Job.close_objection
Job.confirm_recheck = Job.close_objection
Job.complete_objection = Job.close_objection
