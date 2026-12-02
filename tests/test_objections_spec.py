"""Specification tests for proof-reader objections (校对单).

Covers the review-and-release contract:

* raising an objection pins the raise-time sheet position;
* open objections block that signature's signing and press export while
  other signatures remain signable;
* closing binds an explicit recheck revision, recorded together with the
  raise-time position in durable history;
* a second page replacement before closing invalidates a stale recheck;
* two tickets on different positions of one signature gate independently.
"""

import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from folioimpose.job import Job
from folioimpose.manuscript import Page
from folioimpose.objections import Objection, SheetPosition
from folioimpose.output import export_job, preflight

SAMPLES = Path(__file__).resolve().parent.parent / "samples"

P03_POSITION = (1, 2, "front", "right")  # signature 1, sheet 2, front right = logical page 3
P01_POSITION = (1, 1, "front", "right")  # signature 1, sheet 1, front right = logical page 1


def page_material(name):
    return Page.read(json.loads((SAMPLES / name).read_text(encoding="utf-8")))


class ObjectionWorkflow(unittest.TestCase):
    def setUp(self):
        self.job = Job.read(SAMPLES / "field-notes.json")

    def raise_p03(self, reporter="Lin Proof", reason="Tide wording points the wrong way"):
        return self.job.raise_objection(*P03_POSITION, reporter, reason)

    # -- raise-time identity ------------------------------------------------
    def test_raise_pins_sheet_position_and_raise_revision(self):
        ticket = self.raise_p03()
        self.assertIsInstance(ticket, Objection)
        self.assertEqual(ticket.id, 1)
        self.assertEqual(ticket.position.coordinates, P03_POSITION)
        self.assertEqual(ticket.label, "Sheet 2 front right")
        self.assertEqual((ticket.signature, ticket.sheet, ticket.side, ticket.panel), P03_POSITION)
        self.assertEqual(ticket.page_id, "p03")
        self.assertEqual(ticket.raised_revision, "r1")
        self.assertTrue(ticket.is_open and ticket.open and not ticket.closed)
        self.assertEqual(ticket.status, "open")
        # The pinned coordinates really resolve to logical page 3 in the layout.
        placement = self.job.layout[0].sheets[1].front[1]
        self.assertIs(placement.slot.page, self.job.pages[2])
        self.assertEqual(placement.slot.number, 3)

    def test_raise_accepts_position_object_dict_and_placement_styles(self):
        a = self.job.raise_objection(SheetPosition(*P03_POSITION), "A")
        self.assertEqual(a.position.coordinates, P03_POSITION)
        b = self.job.raise_objection({"signature": 1, "sheet": 1, "side": "front", "panel": "right"}, "B")
        self.assertEqual(b.page_id, "p01")
        placement = self.job.layout[0].sheets[0].back[0]  # sheet 1 back left = p02
        c = self.job.raise_objection(placement, "C")
        self.assertEqual(c.position.coordinates, (1, 1, "back", "left"))
        self.assertEqual(c.page_id, "p02")

    def test_objection_on_padding_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "padding"):
            self.job.raise_objection(2, 1, "front", "left", "Proofreader")

    # -- blocking semantics --------------------------------------------------
    def test_open_objection_blocks_that_signature_sign_and_export_others_free(self):
        ticket = self.raise_p03()

        with self.assertRaisesRegex(ValueError, "objection"):
            self.job.sign(1, "Proofreader 1")

        # The other signature is unaffected and can still be signed.
        approval_2 = self.job.sign(2, "Proofreader 2")
        self.assertEqual(approval_2.signer, "Proofreader 2")
        self.assertIsNotNone(self.job.approval_for(self.job.layout[1]))

        findings = preflight(self.job)
        objection_findings = [f for f in findings if "objection" in f.message]
        self.assertEqual(len(objection_findings), 1)
        finding = objection_findings[0]
        self.assertEqual(finding.signature, 1)
        self.assertIn("#1", finding.message)
        self.assertIn("Sheet 2 front right", finding.message)
        self.assertTrue(all(f.signature != 2 or "objection" not in f.message for f in findings))

        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "press.zip"
            target.write_bytes(b"previous package")
            with self.assertRaisesRegex(ValueError, "objection"):
                export_job(self.job, target)
            # A failed export must not overwrite an existing package.
            self.assertEqual(target.read_bytes(), b"previous package")

        self.assertEqual(self.job.open_objections(1), (ticket,))
        self.assertEqual(self.job.open_objections(2), ())
        self.assertEqual(self.job.blocked_signatures(), (1,))
        self.assertTrue(self.job.objection_blocks(1))
        self.assertFalse(self.job.objection_blocks(2))

    def test_closed_objection_releases_signing_and_export(self):
        self.raise_p03()
        self.job.close_objection(1, "r1", "Lin Proof")  # no page change: current rev is r1

        self.assertEqual(self.job.open_objections(), ())
        self.assertFalse(self.job.objection_blocks(1))
        approval = self.job.sign(1, "Proofreader 1")
        self.assertEqual(approval.signature.number, 1)
        self.job.sign(2, "Proofreader 2")

        with tempfile.TemporaryDirectory() as folder:
            target = export_job(self.job, Path(folder) / "press.zip")
            with ZipFile(target) as archive:
                self.assertEqual(archive.namelist(), ["imposed.ps", "manifest.json"])

        self.assertEqual([f for f in preflight(self.job) if "objection" in f.message], [])

    # -- explicit recheck revision + staleness ------------------------------
    def test_close_binds_explicit_revision_and_history_keeps_both_facts(self):
        ticket = self.raise_p03()
        self.job.replace_page("p03", page_material("tide-window-r2.json"))
        self.assertEqual(self.job.pages[2].revision, "r2")

        with self.assertRaisesRegex(ValueError, "identify"):
            self.job.close_objection()  # missing ticket reference

        closed = self.job.close_objection(ticket.id, "r2", "Ivo Proof", "recheck passed")
        self.assertIs(closed, ticket)  # stored instance is mutated in place
        self.assertTrue(closed.is_closed)
        self.assertEqual(closed.status, "closed")
        self.assertEqual(closed.closed_revision, "r2")
        self.assertEqual(closed.recheck_revision, "r2")
        self.assertEqual(closed.closed_by, "Ivo Proof")
        self.assertEqual(closed.closed_note, "recheck passed")
        # Raise-time facts survive on the same record.
        self.assertEqual(closed.position.coordinates, P03_POSITION)
        self.assertEqual(closed.raised_revision, "r1")
        self.assertEqual(closed.page_id, "p03")
        self.assertEqual(closed.reporter, "Lin Proof")

        # The release now allows the corrected signature to be signed.
        self.job.sign(1, "Proofreader 1")
        self.job.sign(2, "Proofreader 2")
        with tempfile.TemporaryDirectory() as folder:
            export_job(self.job, Path(folder) / "press.zip")

        with tempfile.TemporaryDirectory() as folder:
            saved = Path(folder) / "project.json"
            self.job.save(saved)
            reloaded = Job.read(saved)
            self.assertEqual(reloaded.record(), self.job.record())
            record = json.loads(saved.read_text(encoding="utf-8"))
            stored = record["objections"][0]
            self.assertEqual(stored["position"]["signature"], 1)
            self.assertEqual(stored["position"]["sheet"], 2)
            self.assertEqual(stored["position"]["side"], "front")
            self.assertEqual(stored["position"]["panel"], "right")
            self.assertEqual(stored["label"], "Sheet 2 front right")
            self.assertEqual(stored["raised_revision"], "r1")
            self.assertEqual(stored["closed_revision"], "r2")
            self.assertEqual(stored["closed_by"], "Ivo Proof")

    def test_second_page_change_before_close_blocks_stale_recheck(self):
        ticket = self.raise_p03()
        # First replacement: r1 -> r2 (the first 换页).
        self.job.replace_page("p03", page_material("tide-window-r2.json"))
        # Re-check of r2 happens, but a second replacement lands first: r2 -> r3.
        self.job.replace_page("p03", page_material("wide-tide-map-r3.json"))
        self.assertEqual(self.job.pages[2].revision, "r3")

        # The stale r2 recheck must not release the objection.
        with self.assertRaisesRegex(ValueError, "r2"):
            self.job.close_objection(ticket.id, "r2", "Ivo Proof")
        self.assertTrue(ticket.is_open)
        self.assertIsNone(ticket.closed_revision)
        self.assertEqual(len(self.job.open_objections(1)), 1)

        # The objection still independently blocks signature signing/export.
        with self.assertRaisesRegex(ValueError, "objection"):
            self.job.sign(1, "Proofreader 1")
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "press.zip"
            target.write_bytes(b"keep me")
            with self.assertRaises(ValueError):
                export_job(self.job, target)
            self.assertEqual(target.read_bytes(), b"keep me")

        # Only the revision actually current at the pinned position closes it.
        closed = self.job.close_objection(ticket, revision="r3", checker="Ivo Proof")
        self.assertEqual(closed.closed_revision, "r3")
        self.assertFalse(self.job.objection_blocks(1))

        # The oversize r3 artwork still trips the independent trim gate.
        with self.assertRaisesRegex(ValueError, "trim"):
            self.job.sign(1, "Proofreader 1")

    def test_close_without_explicit_revision_binds_current_revision(self):
        ticket = self.raise_p03()
        self.job.replace_page("p03", page_material("tide-window-r2.json"))
        closed = self.job.close_objection(ticket)
        self.assertEqual(closed.closed_revision, "r2")

    def test_double_close_is_rejected(self):
        ticket = self.raise_p03()
        self.job.close_objection(ticket.id, "r1")
        with self.assertRaisesRegex(ValueError, "already closed"):
            self.job.close_objection(ticket.id, "r1")

    # -- independent tickets on one signature --------------------------------
    def test_two_tickets_same_signature_different_positions_gate_independently(self):
        first = self.job.raise_objection(*P03_POSITION, "Lin", "p03 issue")
        second = self.job.raise_objection(*P01_POSITION, "Ava", "p01 issue")
        self.assertEqual([o.label for o in self.job.objections],
                         ["Sheet 2 front right", "Sheet 1 front right"])
        self.assertEqual(len(self.job.open_objections(1)), 2)

        # Closing the p03 ticket must not release the p01 ticket's block.
        self.job.close_objection(first.id, "r1", "Lin")
        self.assertTrue(first.is_closed)
        self.assertTrue(second.is_open)
        self.assertTrue(self.job.objection_blocks(1))
        self.assertEqual(self.job.open_objections(1), (second,))

        with self.assertRaisesRegex(ValueError, "#2"):
            self.job.sign(1, "Proofreader 1")

        findings = [f for f in preflight(self.job) if "objection" in f.message]
        self.assertEqual(len(findings), 1)
        self.assertIn("#2", findings[0].message)
        self.assertIn("Sheet 1 front right", findings[0].message)

        # Film export stays blocked by the surviving ticket even though the
        # other ticket on the same signature was closed.
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "press.zip"
            target.write_bytes(b"untouched package")
            with self.assertRaisesRegex(ValueError, "#2"):
                export_job(self.job, target)
            self.assertEqual(target.read_bytes(), b"untouched package")

        # Signature 2 remains fully usable throughout.
        self.job.sign(2, "Proofreader 2")

        # Closing the second ticket (via the resolve alias + object reference)
        # is what finally releases signature 1.
        resolved = self.job.resolve_objection(second, "r1", "Ava")
        self.assertIs(resolved, second)
        self.assertFalse(self.job.objection_blocks(1))
        approval = self.job.sign(1, "Proofreader 1")
        self.assertEqual(approval.signature.number, 1)

        with tempfile.TemporaryDirectory() as folder:
            export_job(self.job, Path(folder) / "press.zip")

        # Both tickets remain in history with their own positions and closes.
        records = self.job.record()["objections"]
        self.assertEqual([r["id"] for r in records], [1, 2])
        self.assertEqual(records[0]["position"]["panel"], "right")
        self.assertEqual(records[0]["position"]["sheet"], 2)
        self.assertEqual(records[0]["closed_revision"], "r1")
        self.assertEqual(records[1]["position"]["sheet"], 1)
        self.assertEqual(records[1]["closed_revision"], "r1")

    def test_tickets_on_different_signatures_do_not_cross_block(self):
        self.job.raise_objection(1, 2, "front", "right", "Lin")
        # Signature 2's first sheet front right holds logical page 9.
        other = self.job.raise_objection(2, 1, "front", "right", "Ava")
        self.assertEqual(other.page_id, "p09")

        with self.assertRaisesRegex(ValueError, "objection"):
            self.job.sign(1, "P1")
        with self.assertRaisesRegex(ValueError, "objection"):
            self.job.sign(2, "P2")

        self.job.close_objection(1, "r1")
        # Signature 1 is free; signature 2 is still held by its own ticket.
        self.job.sign(1, "Proofreader 1")
        with self.assertRaisesRegex(ValueError, "objection"):
            self.job.sign(2, "Proofreader 2")
        self.job.close_objection(other.id, "r1", "Ava")
        self.job.sign(2, "Proofreader 2")
        with tempfile.TemporaryDirectory() as folder:
            export_job(self.job, Path(folder) / "press.zip")

    # -- persistence / fixture compatibility --------------------------------
    def test_objections_round_trip_through_v1_project_format(self):
        ticket = self.raise_p03()
        self.job.close_objection(ticket.id, "r1", "Lin")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "with-objections.json"
            self.job.save(path)
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["format"], 1)
            reloaded = Job.read(path)
            self.assertEqual(reloaded.record(), self.job.record())
            again = reloaded.objections[0]
            self.assertEqual(again.position.label, "Sheet 2 front right")
            self.assertEqual(again.raised_revision, "r1")
            self.assertEqual(again.closed_revision, "r1")

    def test_v1_fixture_without_objections_loads_as_empty_history(self):
        job = Job.read(SAMPLES / "field-notes-v1-proof-history.json")
        self.assertEqual(job.objections, ())
        self.assertEqual(job.record()["objections"], [])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "roundtrip.json"
            job.save(path)
            self.assertEqual(Job.read(path).record(), job.record())


if __name__ == "__main__":
    unittest.main()
