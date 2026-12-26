"""Read-only access to published mapping proposals."""

import re

from contextlib import contextmanager
from datetime import datetime

from botocore.exceptions import (
    BotoCoreError,
    ClientError,
)

from lakehouse import bronze_reader
from lakehouse import mapping_storage as storage
from lakehouse import mapping_publication as publication

from api.mapping_schemas import (
    MappingDatasetSummary,
    MappingProposalSummary,
    MappingProposalDetail,
    MappingProposalList,
)

from api.mapping_detail_schemas import (
    MappingColumn,
    MappingProfile,
    ProfileColumn,
    MappingDatasetDetail,
)


class ProposalNotFoundError(RuntimeError):
    pass


class ProposalIntegrityError(RuntimeError):
    pass


class ProposalStorageError(RuntimeError):
    pass


class ProposalInputError(ValueError):
    pass


def project(model, data):
    """Explicit response field allowlist."""
    return {
        key: data[key]
        for key in model.model_fields
        if key in data
    }


@contextmanager
def storage_session():
    s3 = None

    try:
        s3 = bronze_reader.get_s3_client()
        yield s3

    except (
        ProposalNotFoundError,
        ProposalInputError,
        ProposalIntegrityError,
    ):
        raise

    except ClientError as exc:

        code = exc.response.get(
            "Error", {}
        ).get("Code")

        if code in {
            "PreconditionFailed",
            "412",
            "NoSuchKey",
            "NoSuchVersion",
            "404",
        }:
            raise ProposalIntegrityError(
                "Published object unavailable or changed"
            ) from None

        raise ProposalStorageError(
            "Object storage request failed"
        ) from None

    except BotoCoreError:
        raise ProposalStorageError(
            "Object storage unavailable"
        ) from None

    except (
        ValueError,
        TypeError,
        KeyError,
        RuntimeError,
        AttributeError,
    ):
        raise ProposalIntegrityError(
            "Invalid proposal metadata"
        ) from None

    finally:
        if s3 is not None:
            s3.close()


def validate_batch_identity(source, batch_id):

    try:
        storage.validate_source(source)
        storage.validate_id(batch_id, "batch ID")

        if len(source) > 128:
            raise ValueError("Source too long")

    except ValueError:
        raise ProposalInputError(
            "Invalid batch identity"
        ) from None


def validate_proposal_identity(
    source, batch_id, proposal_id
):
    validate_batch_identity(source, batch_id)

    try:
        storage.validate_id(
            proposal_id, "proposal ID"
        )

    except ValueError:
        raise ProposalInputError(
            "Invalid proposal ID"
        ) from None


def load_index(s3, source, batch_id, proposal_id):

    if not publication.proposal_ready(
        s3, source, batch_id, proposal_id
    ):
        raise ProposalNotFoundError(
            "Published proposal not found"
        )

    return publication.read_published_index(
        s3, source, batch_id, proposal_id
    )


def build_summary(index):

    data = project(
        MappingProposalSummary, index
    )

    data["proposal_id"] = index["batch_proposal_id"]

    for field in ("created_at", "published_at"):

        data[field] = datetime.fromisoformat(
            data[field].replace("Z", "+00:00")
        )

    return MappingProposalSummary.model_validate(
        data
    )


def build_detail(index):

    summary = build_summary(index)

    datasets = [
        MappingDatasetSummary.model_validate(
            project(MappingDatasetSummary, entry)
        )
        for entry in index["datasets"]
    ]

    return MappingProposalDetail(
        **summary.model_dump(),
        datasets=datasets,
    )


def list_proposals(
    source,
    batch_id,
    *,
    limit=20,
    cursor=None,
):
    validate_batch_identity(source, batch_id)

    if type(limit) is not int or not 1 <= limit <= 50:
        raise ProposalInputError("Invalid page size")

    prefix = (
        f"{storage.PREFIX}/source={source}/"
        f"batch_id={batch_id}/"
    )

    if cursor is not None:
        try:
            storage.validate_id(cursor, "cursor")
        except ValueError:
            raise ProposalInputError(
                "Invalid cursor"
            ) from None

    proposals = []
    next_cursor = None

    # Limit the number of proposal directories
    # inspected per API request.
    scan_budget = min(limit * 3, 150)

    args = {
        "Bucket": storage.BUCKET,
        "Prefix": prefix,
        "Delimiter": "/",
        "MaxKeys": scan_budget,
    }

    if cursor is not None:
        args["StartAfter"] = (
            prefix + f"proposal_id={cursor}/"
        )

    with storage_session() as s3:

        page = s3.list_objects_v2(**args)

        directories = page.get(
            "CommonPrefixes", []
        )

        last_id = None

        for position, directory in enumerate(
            directories
        ):
            key = directory["Prefix"]

            match = re.fullmatch(
                re.escape(prefix)
                + r"proposal_id=([a-f0-9]{32})/",
                key,
            )

            if match is None:
                raise ProposalIntegrityError(
                    "Unexpected proposal directory"
                )

            proposal_id = match.group(1)

            last_id = proposal_id

            if not publication.proposal_ready(
                s3, source, batch_id, proposal_id
            ):
                continue

            index = publication.read_published_index(
                s3, source, batch_id, proposal_id
            )

            detail = build_detail(index)

            proposals.append(
                MappingProposalSummary.model_validate(
                    detail.model_dump(
                        exclude={"datasets"}
                    )
                )
            )

            if len(proposals) >= limit:

                if (
                    position + 1 < len(directories)
                    or page.get("IsTruncated")
                ):
                    next_cursor = last_id

                break

        else:
            if page.get("IsTruncated"):

                if last_id is None:
                    raise ProposalIntegrityError(
                        "Cannot advance proposal cursor"
                    )

                next_cursor = last_id

    return MappingProposalList(
        source=source,
        batch_id=batch_id,
        count=len(proposals),
        proposals=proposals,
        next_cursor=next_cursor,
    )


def get_proposal(source, batch_id, proposal_id):

    validate_proposal_identity(
        source, batch_id, proposal_id
    )

    with storage_session() as s3:

        index = load_index(
            s3, source, batch_id, proposal_id
        )

        return build_detail(index)


def get_dataset(
    source,
    batch_id,
    proposal_id,
    dataset_id,
):
    validate_proposal_identity(
        source, batch_id, proposal_id
    )

    try:
        storage.validate_dataset_id(dataset_id)

    except ValueError:
        raise ProposalInputError(
            "Invalid dataset ID"
        ) from None

    with storage_session() as s3:

        index = load_index(
            s3, source, batch_id, proposal_id
        )

        detail = build_detail(index)

        entry = next(
            (
                item for item in index["datasets"]
                if item["dataset_id"] == dataset_id
            ),
            None,
        )

        if entry is None:
            raise ProposalNotFoundError(
                "Dataset not found"
            )

        receipt = entry["artifact"]

        checks = (
            receipt["source"] == source,
            receipt["batch_id"] == batch_id,
            receipt["batch_proposal_id"] == proposal_id,
            receipt["dataset_id"] == dataset_id,
            receipt["run_id"] == entry["run_id"],
            receipt["mapping_sha256"]
                == entry["mapping_sha256"],
            receipt["original_mapping_sha256"]
                == entry["original_mapping_sha256"],
        )

        if not all(checks):
            raise ProposalIntegrityError(
                "Artifact receipt mismatch"
            )

        artifact = storage.read_mapping_artifact(
            s3, receipt
        )

        identity = artifact["source"]

        if not all((
            identity["manifest_sha256"]
                == index["manifest_sha256"],

            identity["total_rows"]
                == entry["total_rows"],

            identity["sample_rows"]
                == entry["sample_rows"],

            identity["format"]
                == entry["format"],
        )):
            raise ProposalIntegrityError(
                "Artifact source mismatch"
            )

        mappings = [
            MappingColumn.model_validate(
                project(MappingColumn, item)
            )
            for item in artifact[
                "mapping_spec"
            ]["mappings"]
        ]

        raw_profile = artifact["profile"]

        profile_data = project(
            MappingProfile, raw_profile
        )

        profile_data["columns"] = [
            ProfileColumn.model_validate(
                project(ProfileColumn, column)
            )
            for column in raw_profile["columns"]
        ]

        profile = MappingProfile.model_validate(
            profile_data
        )

        dataset = next(
            item for item in detail.datasets
            if item.dataset_id == dataset_id
        )

        return MappingDatasetDetail(
            source=source,
            batch_id=batch_id,
            proposal_id=proposal_id,
            dataset=dataset,
            mappings=mappings,
            profile=profile,
            profile_minimized=artifact[
                "privacy"
            ]["profile_minimized"],
            fully_anonymized=artifact[
                "privacy"
            ]["fully_anonymized"],
        )
