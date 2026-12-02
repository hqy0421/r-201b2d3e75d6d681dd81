# FolioImpose

A desktop workbench for imposing an approved manuscript into nested single-fold booklets. The bundled job and artwork are synthetic. The app uses Python 3.11 and the standard library. Install Tk with your Python distribution if it is packaged separately (for example, `python3-tk` on Debian). Run from the repository root.

```text
python -B -m folioimpose
python -B -m unittest discover -s tests -v
```

A graphical desktop is required for the app. The tests run without a display or network.

## Review and release the sample

1. Select **Tide Window** in the approved manuscript. It belongs to signature 1, sheet 2, front right. Switch to **Back** and **Folded** to inspect the reverse and the binding order.
2. Use **Sign signature** for signature 1 and signature 2. The latter contains logical pages 9–11 followed by five padding slots.
3. Select logical page 3 and use **Replace selected page** with `samples/tide-window-r2.json`. Page 3 remains in front right on the second sheet. Signature 1 requires a new proof. Signature 2 keeps its approval. **Proof history** opens the original signed artwork and paper geometry. **Current layout** returns to the live project.
4. Sign signature 1 again, review **Preflight**, then choose **Export press package**. The resulting ZIP contains artwork in `imposed.ps` and the associated signed geometry in `manifest.json`. Save the working state with **Save as** and reopen the JSON project later.
5. The alternate material `samples/wide-tide-map-r3.json` exceeds its printable panel and causes preflight to block approval and export. **Paper & fold** lets you change dimensions, edge allowance, device turnover and signature capacity.

## Proof objections (校对单)

A proofreader who finds a problem at a specific face page position raises an
objection from the **Objections** dialog (or by clicking a panel on the sheet
canvas and choosing **Raise objection…**). The ticket pins the raise-time
印张位置 — signature, sheet, side and panel (for example `Sheet 2 front right`,
which is logical page 3) — together with the page revision then seated there
and the reporter's note.

- Every **open** objection blocks **signing that signature** (`Job.sign`) and
  **exporting the press package** (`preflight`/`export_job`); the findings
  appear in **Preflight**. Other signatures are unaffected and can still be
  signed. Two tickets on different positions of the same signature gate
  independently: closing one leaves the other blocking.
- Closing is a re-check attestation bound to an explicit 复校版 revision
  (`Job.close_objection(ticket, revision, checker)`). The bound revision must
  still be the revision currently at the pinned position. If a second page
  replacement happens before closing (for example `p03` r1 → r2 → r3), a
  close citing the stale `r2` is rejected with `ValueError` and the ticket
  stays open; only the current revision (`r3`) releases it.
- Each ticket is retained in the project JSON (`objections`) and survives
  **Save as** / reopen. Its record carries both the raise-time sheet position
  (`position`/`label`/`raised_revision`) and the actual close revision
  (`closed_revision`/`closed_by`). Projects written by the baseline without
  the field load as an empty objection history.

```python
from folioimpose.job import Job

job = Job.read("samples/field-notes.json")
ticket = job.raise_objection(1, 2, "front", "right", "Lin Proof", "Tide wording wrong")
job.sign(1, "Proofreader")          # ValueError: open objection #1 blocks signature 1
job.sign(2, "Proofreader 2")       # signature 2 still signs

job.replace_page("p03", Page.read(json.load(open("samples/tide-window-r2.json"))))
job.close_objection(ticket.id, "r2", "Ivo Proof")   # binds the rechecked revision
job.sign(1, "Proofreader 1")       # released
```

## Project and press conventions

- V1 JSON projects embed the logical pages, current stock, signed history and the active approval digests. `samples/field-notes-v1-proof-history.json` is a V1 fixture with an active signature 2 proof and a superseded signature 1 proof after changing p03 to r2.
- The device convention starts with the laid-flat front face, origin at top left. Long turnover uses a vertical flip axis. Short turnover uses the horizontal flip axis, so viewing the reverse uses swapped slots and 180° artwork rotation relative to long turnover.
- Printed artwork is synthetic printable ASCII. The PostScript emits each sheet's front then back at media size. Feed orientation follows the manifest's turnover setting. Review duplex and media setup with the press operator.
- The sheet's fold bisects the stock. Trim is centered in the printable half after accounting for the outside allowance. The manifest uses top-left millimetres. PostScript converts them to bottom-left coordinates in printer points.
- Each binding slot appears once on a physical side. Unused end slots are padding. An edit invalidates each changed signature until it is signed again. The last approved artwork remains available in proof history, including after saving and reopening.
