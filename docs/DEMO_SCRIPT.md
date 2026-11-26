# Executive demo script (20-25 minutes)

**Before the meeting (15 min)**
- Start the studio (`run.bat` / `./run.sh` or `docker compose up`), open http://localhost:8501, browser full screen, zoom 90%.
- Set the knowledge base link in Settings (or `STUDIO_KB_URL`).
- Do one dry run: load `CG_PUB_UTIL.zip`, convert `plan/poc_cdc.plan` (like-for-like, PySpark on-prem), generate test data, run it.
  Keep the Ab Initio outputs from your server run of the same zip ready to upload.
- Restart the app (Ctrl+C, start again) so the demo starts clean.

| # | Page | Do | Say (key message) |
|---|---|---|---|
| 1 | Home | Show the 6-step journey. Upload `CG_PUB_UTIL.zip`, press **Analyse sandbox**. | "We start from your real code. Nothing is executed - we read the files." |
| 2 | Home | Point at the cards and key findings. | "In under a minute: 254 graphs, 26 plans, 93 psets, 8,300+ components, 961 dependencies - and the risks: 11 other projects or hard-coded locations it needs, 49 missing references, mixed Co>Op versions." |
| 3 | External dependencies | Show the UTIL_PUB / REST groups and hard-coded paths. | "Scope is known before we start: these projects must come with the migration." |
| 4 | Lineage → Interactive explorer | Click `poc_cdc.plan`, expand pset → graph → DML. Switch to dataset lineage. | "Any object, its impact both ways - this is your impact analysis for change." |
| 5 | Lineage → Plan orchestration | Choose `plan/poc_cdc.plan`. | "The schedule-level view: which plan runs which pset and graph." |
| 6 | Dataset catalogue | Filter role = input table / output; search a path. | "Every input, lookup and output - the basis for data-migration and reconciliation scope." |
| 7 | Migration strategy | Show recommendation counts and rule. | "Two choices per process: 1:1 for speed of proof, or redesign for run cost - transparent rules, your call." |
| 8 | Migration workbench | Like-for-like, Migration-driven, One object = `plan/poc_cdc.plan`, PySpark on-prem. **View mapping**. Switch Mode to Spec-driven to show the editable spec, back to migration. Press **Convert**. | "You choose objects and technology - one, many or all. You see the mapping before any code exists." |
| 9 | Conversion results | Cards, *Not converted / review* tab, *Generated code*, *Run steps*. | "Nothing hidden: what converted, what needs review, what didn't and why - and how to run it." |
| 10 | Test data & run | **Generate test data**, show CDC cases and download zip. **Run converted process**. | "Same data feeds Ab Initio and Spark - that is how we prove equivalence." |
| 11 | Regression | Upload the Ab Initio outputs, **Reconcile**. | "Record-by-record proof. PASS means identical results; any difference is shown to the field." |
| 12 | Knowledge base | Search "CDC", click **Open enterprise knowledge base**. | "Backed by a dedicated migration knowledge base." |
| 13 | Assistant | Ask "Which other sandboxes are needed?" and "What uses mp/poc_cdc.mp?" | "Anyone can interrogate the estate in plain English." |

**Close:** "From sandbox upload to reconciled Spark output in one flow; the same applies to the remaining 253 graphs, wave by wave."

**If asked**
- *Does it run Ab Initio?* No - Ab Initio runs on your server with the same data; the studio reconciles.
- *What about what can't be converted?* Listed per component with the reason; it becomes the manual backlog, sized up front.
- *Where does it run?* A laptop, a VM or a container; no internet needed for analysis, conversion or the offline assistant.
