# XMUM DRL Coursework Submission Package · Team `DRL-Pridelogix`

**Coursework Rubric:** `XMUM.OAA - 100/2/8-V3.0` (40% Total: 30% Report & Code + 10% Presentation & Q&A)  
**Industry Partner:** PrideLogix (Malaysia) · **Contact:** Jentsch Wong

---

## Complete Submission Contents

| Rubric Deliverable | Files in This Folder | Verification Status |
| :--- | :--- | :--- |
| **1. Technical Report** *(≤5 content pages + Appendices A & B)* | `DRL-Pridelogix_Report.pdf` (print-verified PDF), `DRL-Pridelogix_Report.html`, `DRL-Pridelogix_Report.md` | Verified 4-page technical body (≤5-page limit) + Page 5 Appendices A (Partner Confirmation slot) & B (XMUM Marking Rubric) |
| **2. Visual Poster** *(concise summary for non-specialist audience)* | `DRL-Pridelogix_Poster.pdf`, `DRL-Pridelogix_Poster.png`, `DRL-Pridelogix_Poster.html` | Visually inspected 1920×1080 landscape executive poster |
| **3. 10-Minute Industry Pitch Deck & Q&A** | `DRL-Pridelogix_Presentation/DRL-Pridelogix_Presentation.html` (13 slides, offline Chrome, keyboard `→`/`←`/`F`), `contact.png`, `DRL-Pridelogix_Speaker_and_QA_Notes.md` | Visually inspected via `render_preview.py` (`contact.png`) + strict 10:00 pacing & 12 Q&A answers |
| **4. Figures (300 DPI)** | `figures/fig1_learning_curves.png` … `figures/fig6_policy_explainability_replay.png` | Visually inspected, zero overlap, regenerated via `python evaluate.py` |
| **5. Code, Checkpoints & Live Demo SQLites** | `code_and_artifacts/DRL-Pridelogix_Code_Submission_Guide.md`, `evaluation_tables.md`, `manifest.json`, `protocol.json`, `SHA256SUMS.txt`, `checkpoints/` (4 hot-pluggable models), `ppo-plus/` (built-in `Pridelogix-App` drop-in bundle), `demo_sqlite/` (4 validated importable `.sqlite` logs) | `61/61` SHA-256 checksums, `40/40` deterministic replays, `12/12` validated SQLites, `114/114` automated tests |

---

## Pre-Upload Final Checklist for Team Leader
- [ ] Attach PrideLogix's signed collaboration confirmation email/letter (from Jentsch Wong) to Appendix A of `DRL-Pridelogix_Report.pdf` (already reserved outside the 5-page limit).
- [ ] Verify team member names/IDs on the LMS submission form (all files are already prefixed with team name `DRL-Pridelogix`).
- [ ] Optional live demo during Q&A: import `code_and_artifacts/demo_sqlite/demo_delay_storm_24401.sqlite` into PrideLogix Visual Manager Workspace (`launcher.py`) or standalone `Pridelogix-App`.
