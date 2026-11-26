# Running converted code

## PySpark on-prem
`spark-submit --master yarn --py-files app.zip plans/<plan>.py --path-map OLD=NEW`. Local test: `python plans/<plan>.py --master "local[*]"`.
Exit code 0 = success, 1 = failure, so Control-M / Autosys / cron can call it in place of the Ab Initio plan.

## PySpark on AWS
EMR: upload the package and data to S3, add the steps in `aws/emr_steps.json`. Glue 4.0+: use `aws/glue_job.py` with `--OBJECT`, `--CONFIG`, `--PATH_MAP`.
Orchestrate with Step Functions or MWAA.

## Databricks
Import the package, put data in a Unity Catalog volume, `databricks bundle deploy` with the generated `databricks.yml` or create jobs from
`databricks/job_*.json`. Plan task ordering becomes task dependencies.

## Pattern Ops
`python pattern_engine.py pipelines/<graph>.yaml --config config/<pset>.json`. Behaviour changes are YAML edits; patterns are shared code.

## Paths and parameters
Original Ab Initio paths are kept. Map them at run time with `--path-map /old/dir=/new/dir` (or s3://, /Volumes/...).
Parameters computed at runtime by shell/PDL in Ab Initio are listed in the conversion report and must be passed with `--param NAME=VALUE`.

## Plan ordering
Task ordering links found in the .plan are honoured; tasks without links run in parallel in one Spark session (e.g. `poc_cdc.plan`, 5 tasks).
