# XMUM DRL Coursework Submission Package · Team `DRL-Pridelogix`

**Coursework Rubric:** `XMUM.OAA - 100/2/8-V3.0` (40% Total: 30% Report & Code + 10% Presentation & Q&A)  
**Industry Partner:** PrideLogix (Malaysia) · **Contact:** Jentsch Wong

---

## Complete Submission Contents

| Rubric Deliverable | Files in This Folder | Verification Status |
| :--- | :--- | :--- |
| **1. Technical Report** *(≤5 content pages + Appendices A & B)* | `DRL-Pridelogix_Report.docx` (native editable Word document), `DRL-Pridelogix_Report.pdf` (Word-exported PDF) | Print-verified **4-page technical body** (≤5-page limit, zero split tables, 6 embedded figures including CVPR architecture diagram) + **Page 5 Appendices A** (Partner Confirmation slot) & **B** (verbatim XMUM Marking Rubric) |
| **2. 5-Page Visual Poster** *(16:9 CVPR/NeurIPS style)* | `DRL-Pridelogix_Poster.pdf` (5-page widescreen PDF), `poster_pages/DRL-Pridelogix_Poster_Page_01.png` … `Page_05.png` | Visually inspected all 5 pages (`1920×1080` widescreen, 3-second squint test, muted academic palette on white, zero overlap, publication math typography) |
| **3. Figures (300 DPI + CVPR Architecture)** | `figures/fig0_cvpr_architecture.png` + `figures/fig1_learning_curves.png` … `figures/fig6_policy_explainability_replay.png` | Visually inspected, zero overlap; `fig1`–`fig6` regenerated reproducibly via `python evaluate.py` |
| **4. Code, Checkpoints & Live Demo SQLites** | `code_and_artifacts/DRL-Pridelogix_Code_Submission_Guide.md`, `evaluation_tables.md`, `manifest.json`, `protocol.json`, `SHA256SUMS.txt`, `checkpoints/` (4 hot-pluggable models), `ppo-plus/` (built-in `Pridelogix-App` drop-in bundle), `demo_sqlite/` (4 validated importable `.sqlite` logs) | `61/61` SHA-256 checksums, `40/40` deterministic replays, `12/12` validated SQLites, `45/45` core DRL & governance tests across 8 modules, `0` hard violations |

*(Internal team discussion materials—including `docs/coursework-study-report.md` and `docs/team-discussion-deck/`—remain outside the submission folder in `docs/`.)*

---

## Pre-Upload Final Checklist for Team Leader
- [ ] Open `DRL-Pridelogix_Report.docx` in Microsoft Word, insert/paste PrideLogix's signed collaboration confirmation email/letter (from Jentsch Wong) inside Appendix A (Page 5, excluded from the 5-page technical limit), and re-export PDF if edited.
- [ ] Verify team member names/IDs on the LMS submission form (all deliverables are prefixed with team name `DRL-Pridelogix`).
- [ ] Optional live demo during Q&A: import `code_and_artifacts/demo_sqlite/demo_delay_storm_24401.sqlite` into PrideLogix Visual Manager Workspace (`launcher.py`) or standalone `Pridelogix-App`, and hot-swap `checkpoints/ppo-on-15.zip` ↔ `checkpoints/dqn-on-14.zip` live in **Operations Settings → DRL staffing model (Hot-Plug)**.
