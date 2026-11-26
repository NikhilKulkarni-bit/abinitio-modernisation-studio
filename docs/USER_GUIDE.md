# Ab Initio Modernisation Studio - User Guide

## 1. What it is
A browser app (Streamlit) that reads an Ab Initio sandbox and walks through the whole modernisation journey:
**Analyse → Lineage → Strategy → Convert → Test data → Regression**, plus a knowledge base and an assistant.
Analysis only *reads* files. Conversion, test data, local runs and regression happen **only when you press that action's button**.

## 2. Install and start

### Option A - native (Windows, macOS, Linux)
Prerequisites: Python 3.10-3.12. Java 17 only if you want to run converted code locally (button "Run converted process").
1. Unzip `abinitio_modernisation_studio.zip` to a folder, e.g. `C:\studio` or `~/studio`.
2. Start it:
   - Windows: double-click `run.bat` (or run it from a command prompt).
   - macOS / Linux: `./run.sh`
   The first start creates `.venv` and installs `requirements.txt` (needs internet or a PyPI mirror once).
3. Open http://localhost:8501 in Chrome or Edge.

Manual alternative: `python -m venv .venv`, activate it, `pip install -r requirements.txt`, `streamlit run app.py`.

**Windows notes**
- Python 3.10, 3.11 or 3.12 (64-bit). Tested on 3.10, 3.11 and 3.12.
- For "Run converted process": install Java 17 (e.g. Eclipse Temurin 17), set `JAVA_HOME` and add `%JAVA_HOME%\bin` to `PATH`;
  check with `java -version` in a new command prompt before starting `run.bat`.
- No `winutils.exe` / `HADOOP_HOME` is needed: on Windows the converted code reads and writes local files through Python.
  (Parquet / Delta output formats still need winutils on Windows; use the default Ab Initio text format for the demo, or Docker.)
- If a corporate proxy blocks `pip`, set `PIP_INDEX_URL` to your internal mirror before running `run.bat`.
- If you run `streamlit run app.py` yourself instead of `run.bat`, first run `set PYTHONUTF8=1`.

### Option B - Docker
1. `docker compose up --build` in the unzipped folder (or `docker build -t abi-studio . && docker run -p 8501:8501 -v %cd%/work:/work abi-studio`).
2. Open http://localhost:8501. Java and Spark are included in the image.

### Optional settings (environment variables)
| Variable | Purpose |
|---|---|
| `STUDIO_KB_URL` | Link to the enterprise knowledge base (e.g. Confluence space). Can also be set in the sidebar Settings. |
| `STUDIO_THEME` | Default visual theme: `capgemini` (default), `midnight` (dark), `private` (ivory and teal, serif headings) or `graphite` (white and emerald). Viewers can switch theme any time with the Theme button in the top bar, or open a link with `?theme=midnight`. |
| `STUDIO_WORK` | Where uploads, packages, test data and runs are stored (default `~/abi_studio_work`). |
| `OPENAI_API_KEY` (+ `OPENAI_MODEL`) | Assistant phrases answers with OpenAI. Optional. |
| `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_DEPLOYMENT` | Same with Azure OpenAI. Optional. |
Without an LLM key the assistant works fully offline. Never put keys in files you share; set them in the shell before starting.

## 3. Page by page

### Home - load and summary
1. Zip the **whole sandbox folder** (the one containing `mp/`, `pset/`, `dml/`, `.project.pset`).
2. Drop it on *Ab Initio sandbox*. Optional: add zips of common projects / other sandboxes it uses (e.g. `UTIL_PUB`).
   Or type folder paths if the sandbox is already on the machine.
3. Press **Analyse sandbox**. Progress is shown; it takes under a minute for ~900 files.
4. The page shows the journey tracker, counts (graphs, plans, psets, xfr, dml, ksh...), key findings and the object mix.
   **Download full analysis workbook** gives an Excel with 13 sheets.

### Sandbox analysis
Tabs: Inventory (by type and folder), Graphs (with per-graph components, parameters and a component-flow diagram), Psets, Plans
(tasks and ordering), Component types, Gaps & unreferenced, Versions & hard-coding, All dependencies (filterable).

### External dependencies
Answers "is it looking for more sandboxes or external objects?": every other sandbox / common project referenced through project
parameters (`$UTIL_PUB_XFR`, `$REST_*`, ...), hard-coded locations (`/home/...`, `/disk2/...`), missing files, and each individual
reference grouped by variable. Upload the missing projects as extra sandboxes on Home and re-analyse to resolve them.

### Lineage
- **Interactive explorer**: click any plan / pset / graph / xfr / dml / ksh node to expand what it uses and what uses it; second tab
  inside shows dataset lineage. Works offline.
- **File lineage**: producer → shared file → consumer diagram and table, searchable, CSV download.
- **Object profile & dependencies**: pick any object. For a graph, pset or plan you first get a plain-language summary of what it does,
  headline counts (components, inputs, lookups, outputs, XFR, DML), the component flow in execution order, a component table with the
  target construct and conversion status, datasets with roles, and the XFR/DML/DBC it uses (sandbox files open in place). Each component
  type has a "component definition" panel taken from `kb/components_definition.txt` (set `STUDIO_COMPONENT_DEFS` to use another file).
  For plans, the task table shows task → pset → graph. Below that: the dependency diagram with depth and direction (uses / used by);
  missing files outlined red, external dashed.
- **Plan orchestration**: plan → tasks → pset → graph → xfr/dml/dbc, with task ordering.

### Dataset catalogue
Every dataset usage with its role: input, lookup, output, intermediate, input/output table, queue, NoSQL, SQL, web service.
Filter by role, path status (static / runtime-built / parameter), component type or text. "Unique files" shows writers and readers per file.

### Migration strategy
Explains like-for-like vs redesign and migration-driven vs spec-driven, and recommends an approach per graph using a stated rule
(library coverage and share of sort/partition plumbing).

### Migration workbench (nothing is converted until you press Convert)
1. **Approach**: like-for-like or redesign. **Mode**: migration-driven or spec-driven.
2. **Scope**: one object, multiple objects or all objects (filter by plan / pset / graph). A plan pulls in its psets and graphs.
   For one or multiple objects, "About the selected object" shows the same object profile as the Lineage page (summary, component flow,
   mapping, definitions, datasets, XFR/DML). It is read-only.
3. **Technology**: PySpark on-prem, PySpark on AWS, Databricks or Pattern Ops; optionally a different one per object.
4. **View mapping**: component-by-component and rule-by-rule mapping with status, before any code is written.
5. Spec-driven only: read the functional spec, edit the YAML technical spec, tick *approved*.
6. **Convert**: one package per technology.

### Conversion results
Counts of fully / partially / not converted objects and coverage; lists every unconverted and partial item with the reason,
parameters Ab Initio computes at run time, missing references, redesign changes and plan assumptions; full mapping; a code browser;
**Run steps** for the chosen target; downloads (package zip, report, run steps, mapping CSVs).
Status meanings: *converted* = generated by a verified rule; *partial* = generated, reviewer must confirm; *pass-through* = not needed in
Spark; *removed* = dropped by redesign; *unconverted* = no rule, needs manual work. Nothing is guessed.

### Test data & run
1. Choose a converted package (or just objects).
2. Set records per file and seed. Run parameters derived from the clock (e.g. `cdc_file_date`) are pinned so both sides produce the same file names.
3. **Generate test data** → table of files with their original Ab Initio paths, CDC cases covered, preview, **zip download** with a README.
4. **Run converted process** (PySpark on-prem / AWS / Pattern Ops packages): runs locally with Spark; original directories are mapped to a
   private work folder, nothing outside it is written. Shows status per run and the outputs (downloadable).

### Running Ab Initio with the same data (on your Ab Initio server)
1. Back up the target directories (history files are rewritten in place by CDC graphs).
2. Copy each file from the zip to the Ab Initio path shown in `TEST_DATA_README.md`.
3. Run the plan / graph (GDE, `air sandbox run plan/<plan>.plan`, or Control>Center) with the same run parameters.
4. Collect the output files listed on the Regression page.

### Regression
1. Pick the converted run. The page lists the expected Ab Initio outputs (matched by file name).
2. Upload the Ab Initio outputs (files or one zip). 3. Press **Reconcile**.
Result: PASS / FAIL banner, per output status (MATCH, DIFFERENCES, MISSING FILE), and differences: records only in Ab Initio,
only in target, and keys whose fields differ (field named). Same-value-different-text (e.g. `004` vs `4`) is reported separately.
Download the Excel report. *Ad-hoc file comparison* compares any two files with a chosen DML and key.

### Knowledge base
Search or browse methodology, pattern library, run guides, regression rules, FAQ and the component / function mapping tables
(generated from the converter, so they always match what it does). **Open enterprise knowledge base** opens your configured link.
Add your own articles as Markdown files in `kb/`.

### Assistant
Ask in plain English: inventory, "what uses X", "what does X use", lineage of a file, missing / external, unreferenced objects,
conversion coverage, component and function mappings, how to run on a target. Answers cite the analysis and KB.

## 4. Limits to state openly
- Ab Initio itself is not run by the studio; it runs on your server with the downloaded data.
- Paths and parameters computed at run time by shell / PDL cannot be resolved statically; they are listed, not guessed.
- Lookups, vectors/loops, meta-programming (`read_file`, `record_info_item`) and some component types are reported as unconverted.
- Generated code compiles for the whole sample sandbox; behaviour is proven only where regression has been run.
