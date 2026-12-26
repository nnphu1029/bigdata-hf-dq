# MedHarmoniQ Backend Ingestion

## Scope

- Hospital file upload and synthetic data generation.
- Landing storage and batch manifests.
- Multi-format Bronze ingestion.
- CSV, JSON, JSONL, NDJSON and XLSX support.
- Spark-based source inspection.
- Dataset profiling and mapping proposals.
- Airflow orchestration.
- FastAPI pipeline and mapping interfaces.

Mapping proposals require human approval before
the Harmonization Pipeline can begin.

## Infrastructure

Compute CI:
- FastAPI
- Spark Master and Worker 1
- S3-compatible object storage
- PostgreSQL metadata

ASUS:
- Airflow
- Spark Worker 2

## Python environments

Create separate virtual environments using the Python
versions recorded in requirements/.

Install the corresponding package snapshots:

- requirements/api.lock.txt
- requirements/generator.lock.txt
- requirements/ml.lock.txt

The application currently uses PYTHONPATH=src.

## Configuration

Copy the example files from config/ to:

~/.config/medharmoniq/s3.env
~/.config/medharmoniq/airflow.env

Replace placeholder credentials and adjust endpoints.
Protect the configuration directory with mode 700
and credential files with mode 600.

Never commit actual credentials.

## Spark

Use Spark 3.5.10 with the dependencies recorded
in spark/dependencies.sha256.

Install the matching JARs on both Spark hosts.
Verify their SHA256 checksums before deployment.

The compose files are overrides for the existing
Spark infrastructure, not standalone deployments.

## Airflow

Install the Ingestion DAG from airflow/ into the
existing Airflow DAG directory.

Configure SSH access from ASUS to Compute CI.
The remote execution account must have the required
permissions for the existing Spark launcher.

## FastAPI

Review the paths, account and environment settings
in systemd/ before installing the startup script
and Systemd unit.

The API listens on localhost port 8000.

## Validation

- Python and shell syntax checks.
- Git-index snapshot import validation.
- API route validation.
- Generator and hospital-upload ingestion tests.
- Mapping proposal publication tests.
- Airflow retry and reuse checks.
- S3 credential rotation and access checks.

## Limitations

- Existing infrastructure must be provisioned separately.
- Deployment files contain host-specific paths and IPs.
- Python snapshots are not hash-locked environments.
- Remote AI is disabled by default.
- User authentication and TLS require further work.
- Full clean-host deployment has not been validated.
- Large-scale performance benchmarking is pending.
- Harmonization and downstream pipelines are excluded.
