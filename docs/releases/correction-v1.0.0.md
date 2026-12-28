# MedHarmoniQ - Correction v1.0.0

## Release information

- Component: B4 - Correction and Human Review
- Branch: feature/spark-lakehouse
- Baseline: dq-v1.0.0
- Release: correction-v1.0.0
- Date: 2026-12-28
- Scope: Distributed correction backend

## Implemented capabilities

### Correction preparation and proposal generation

- Verified DQ publication and input resolution.
- Version-pinned Delta snapshot extraction.
- Group-based correction preparation.
- Rule-based correction proposal generation.
- Immutable proposal publication and SHA256 verification.
- Advisory-only AI assistance with batching and caching.
- Bronze evidence retrieval and source verification.

### Human review

- Persistent correction run and proposal registration.
- Approval, rejection and accepted-risk decisions.
- Immutable decision history.
- Proposal and manifest fingerprint verification.
- Shared review locking and active-run constraints.
- Manual correction preparation and validation.
- Statistical finding review and decision ledger.

### Correction execution

- Approved execution plan publication.
- Distributed UPDATE and DELETE execution.
- Snapshot revision instead of original CDM mutation.
- Record-level audit and duplicate lineage.
- Execution ledger and state transitions.
- Post-correction DQ recheck.
- Before/after rule comparison.
- Verified recheck publication.

### Rollback and successor

- Parent snapshot restoration.
- Preservation of previously verified revisions.
- Rollback publication and verification.
- DQ rule equivalence validation.
- Explicit user confirmation for rollback.
- Successor correction run creation.
- No automatic successor after execution or rollback.

## Architecture

    FastAPI
       |
       v
    Airflow
       |
       v
    Compute CI / Correction Orchestrator
       |
       +--> PostgreSQL Metadata and Review Ledger
       |
       +--> Spark Distributed Execution
       |
       +--> MinIO / Delta Lake
       |
       +--> DQ Recheck and Comparison

The original harmonized CDM publication remains immutable.
Correction execution publishes a separate snapshot revision.

## API integration

API prefixes:

- /api/v1/pipelines/correction
- /api/v1/correction-review
- /api/v1/correction-lifecycle

The API supports proposal pipeline submission, publication
retrieval, human review decisions, correction execution,
rollback, successor creation and lifecycle status retrieval.

The API runtime is isolated from the heavy ML and Spark runtime.

## Airflow integration

DAGs:

- medharmoniq_correction_proposal_pipeline
- medharmoniq_correction_lifecycle_pipeline

Lifecycle modes:

- execute
- rollback
- successor

Both DAGs are manually triggered.
Correction jobs share a Compute CI execution lock.
Automatic retries are disabled for state-changing workflows.

## Deployment requirements

- Existing MedHarmoniQ ingestion, harmonization and DQ stack.
- Compute CI ML Python environment.
- Separate FastAPI Python environment.
- Spark cluster and Delta Lake runtime.
- MinIO object storage.
- PostgreSQL metadata database.
- Airflow scheduler and SSH connectivity.

Required local configuration:

- ~/.config/medharmoniq/s3.env
- ~/.config/medharmoniq/metadata.env

API startup script:

- deploy/ingestion/systemd/medharmoniq-start-api.sh

Airflow definitions:

- deploy/ingestion/airflow/

API dependency lock:

- deploy/ingestion/requirements/api.lock.txt

Secrets and environment credentials must not be committed.

## Functional acceptance results

| Component | Result |
|---|---|
| Rule-based correction | PASS |
| AI advisory | PASS |
| Manual correction engine | PASS |
| Statistical review engine | PASS |
| Human review ledger | PASS |
| UPDATE executor | PASS |
| DELETE executor | PASS |
| DQ recheck and comparison | PASS |
| Rollback UPDATE | PASS |
| Rollback DELETE | PASS |
| Successor engine | PASS |
| API integration checks | PASS |
| Live API deployment | PASS |
| Airflow deployment | PASS |
| Successor E2E | PASS |
| Human Review E2E | PASS |
| Rollback E2E | PASS |
| Execution E2E | FAILED - RECOVERED |
| Receipt parser regression | 10/10 PASS |
| Initial Correction Proposal E2E | NOT RUN |

## Integration validation

- Correction Proposal API: 15/15.
- Human Review API: 19/19.
- Execution Orchestrator: 11/11.
- Rollback Orchestrator: 12/12.
- Lifecycle Dispatch: 16/16.
- Lifecycle API: 17/17.

Total integration checks: 90/90.

Additional receipt parser regression checks: 10/10.

These checks are separate from live end-to-end acceptance.

## Execution E2E incident

The correction executor and DQ recheck completed successfully.

The execution orchestrator failed while parsing the publication
receipt because its parser expected exactly one OUTPUT and SHA256
entry in the subprocess output.

The parser was updated to identify the DQ recheck manifest path
and its associated SHA256 receipt.

Recovery reused the existing immutable DQ recheck publication.
DQ comparison and recheck ledger registration were completed
without rerunning the correction executor or full DQ pipeline.

Final recovery state:

- Execution: APPLIED.
- DQ recheck: VERIFIED.
- DQ comparison: VERIFIED.
- Parser regression: 10/10 PASS.

The original Airflow failure remains part of the audit history.

A new complete execution E2E run after the parser fix has not
been performed.

## Observed correction results

For the CONDITION_DATE_ORDER execution:

| Metric | Before | After |
|---|---:|---:|
| Records | 10095 | 10095 |
| Rule findings | 225 | 220 |
| Total findings | 411 | 408 |
| Issue groups | 16 | 15 |
| Affected persons | 135 | 132 |
| Clean persons | 199 | 202 |
| DQ score | 59.58 | 60.48 |

- UPDATE operations: 10.
- DQ publication validation: 37/37.
- Original CDM mutations: 0.

These results describe the corrected revision before rollback.

## Final rollback acceptance

- Airflow lifecycle DAG: SUCCESS.
- Execution ledger: ROLLED_BACK.
- Rollback ledger: VERIFIED.
- Successor: USER_DECISION_REQUIRED.

The verified rollback is retained without automatically opening
another correction run.

## Release validation

- Python source files parsed: 56.
- Untracked direct internal import dependencies: 0.
- Shell syntax checks: 5/5.
- API pip check: PASS.
- ML pip check: PASS.

The dependency inspection is a static direct-import check.
A clean installation from lockfiles has not been verified.

## Known limitations

- Initial Correction Proposal E2E was not executed because no
  eligible independent DQ batch was available.
- Full Execution E2E after the receipt parser fix remains pending.
- Manual Correction and Statistical Review engines are available,
  but dedicated API integration remains pending.
- Manual selection on successor revisions requires further validation.
- API authentication and RBAC are not implemented in this release.
- API deployment is intended for a trusted internal environment.
- Fresh-environment deployment validation remains pending.
- Full-scale 100K, 1M and 10M benchmarks are deferred.

## Excluded scope

- Frontend redesign.
- Gold pipeline.
- Legacy correction implementations.
- Demo approval scripts.
- Large-scale performance benchmarking.

## Next development phase

Continue with the remaining backend roadmap milestones.
Complete frontend integration and outstanding acceptance tests.
Perform system-wide benchmarking after the main pipeline is complete.

## Release conclusion

The core correction backend has completed functional acceptance,
including distributed correction, human approval, DQ verification,
rollback and successor management.

This release establishes the B4 backend baseline with documented
end-to-end acceptance limitations. It does not claim full
production readiness or complete E2E coverage.
