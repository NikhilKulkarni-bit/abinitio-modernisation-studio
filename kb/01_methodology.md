# Migration methodology

## Overview
The studio follows a five-step, evidence-based path: Analyse -> Lineage -> Choose approach -> Convert -> Prove (regression).
Every number shown is read directly from the sandbox files (.mp, .pset, .plan, .xfr, .dml, .dbc, .ksh). Nothing in the sandbox is executed.

## Analyse
The analyser counts every object type, resolves every reference (sandbox, missing, external, runtime-built), builds the
dataset catalogue (input, lookup, output, intermediate, tables, queues, NoSQL, web services) and file lineage.
References to `$OTHER_PROJECT/...` parameters identify other sandboxes/common projects needed; upload them as extra sandboxes to resolve them.

## Like-for-like vs redesign
Like-for-like keeps one target step per Ab Initio component, the same files, layouts and order: fastest to prove with regression.
Redesign produces a Spark-native pipeline: Sort/Partition/Replicate/Gather plumbing is removed or collapsed, outputs can be Parquet/Delta,
and recognised patterns (e.g. CDC) can become MERGE statements. Redesign is usually phase 2 after like-for-like is proven.

## Migration-driven vs spec-driven
Migration-driven generates code straight from the Ab Initio objects. Spec-driven first produces a reviewable specification
(YAML + functional spec in Markdown) per graph; the business/SME reviews or edits it, and code is generated from the approved spec.
Spec-driven is recommended for regulated processes where sign-off of the logic is required before build.

## Scope of conversion
One object, several objects or all objects can be selected. Selecting a plan pulls in its psets and graphs; selecting a pset pulls in its graph.
Each run produces a package (code, configs, spec, mapping CSVs, conversion report, run steps) as a zip.

## What "unconverted" means
The converter never guesses. A component or rule it cannot translate with a verified rule is marked unconverted with the reason
(e.g. lookup function, vector loop, meta-programming, component type without a library rule). Partial = generated but a reviewer must
confirm (e.g. JDBC credentials, rollup templates). Pass-through = not needed on Spark. Removed = dropped by redesign.
