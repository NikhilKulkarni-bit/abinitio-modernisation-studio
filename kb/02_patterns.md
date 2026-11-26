# Pattern library

## CDC (change data capture)
Detected when a graph reads a history and a current file, joins them on a key with a full-record compare flag, filters on the flag
and writes a CDC file and a rewritten history file (e.g. `poc_cdc.mp`). Implemented once in `abi_runtime.cdc`:
changed + new current records go to the CDC file; the new history = unchanged + changed + new + history-only records.
Which side's record is kept for unchanged keys follows the join transform (`out.* :: in1.*` -> current record).
The history file is rewritten in place - back it up before running.

## SCD type 1 / type 2
Graphs such as `cg_util_scd1_v1.mp` and `cg_util_scd2_test.mp` follow slowly-changing-dimension logic. In Databricks/Delta the redesign
target is `MERGE INTO`. Like-for-like conversion keeps the component steps.

## Generic extract / load utilities
Utility graphs driven by psets (e.g. `dif_util_src_extr_v2.mp`, `json_dif_util_src_extr.mp`) are converted once; each pset becomes a JSON config.
