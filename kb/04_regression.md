# Regression and reconciliation

## Approach
1. Generate deterministic test data in the studio (same seed = same files). 2. Download the zip and run the Ab Initio plan/graph on the
Ab Initio server with those inputs. 3. Run the converted code on the same inputs in the studio. 4. Upload the Ab Initio outputs. 5. Reconcile.

## Comparison rules
Record level: exact-line multiset comparison (order ignored, duplicates counted). Key level: keys only in Ab Initio, only in target,
and keys whose field values differ, with the field named. Decimals compare numerically and dates as dates; differences that are only
textual (e.g. leading zeros) are reported separately as "same value, different text".

## CDC test cases
Generated CDC data covers unchanged, changed, new, history-only, duplicate keys in current and empty fields.

## Why Ab Initio is not run by the studio
The studio has no Ab Initio Co>Operating System or licence; Ab Initio runs on the customer server with the downloaded test data.
