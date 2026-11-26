# Ab Initio Modernisation Studio

Executive web app (Streamlit) to analyse an Ab Initio sandbox, show file and object lineage, list external needs and datasets,
choose a migration strategy, convert selected objects to PySpark on-prem / PySpark on AWS / Databricks / Pattern Ops,
generate test data, run the converted process and reconcile it against Ab Initio outputs. Includes a knowledge base and an assistant.

## Quick start
| | Command | Then open |
|---|---|---|
| Windows | double-click `run.bat` | http://localhost:8501 |
| macOS / Linux | `./run.sh` | http://localhost:8501 |
| Docker | `docker compose up --build` | http://localhost:8501 |

Needs Python 3.10-3.12 (native) and Java 17 only for "Run converted process" (see Windows notes in the guide). The sample sandbox is in `samples/CG_PUB_UTIL.zip`.

- Full instructions, page by page: `docs/USER_GUIDE.md`
- Customer demo script: `docs/DEMO_SCRIPT.md`
- Knowledge base articles: `kb/*.md` (add your own Markdown files here)

Analysis only reads files; graphs, plans and scripts are never executed. Conversion, test data, runs and regression happen only
when you press their buttons. Ab Initio itself is not run by the studio.
