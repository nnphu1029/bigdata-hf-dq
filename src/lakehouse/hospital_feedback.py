"""Privacy-safe hospital feedback after Silver publication."""

import hashlib
import json
import os
import smtplib
import ssl

from email.message import EmailMessage
from botocore.exceptions import ClientError


def write_once(s3, key, payload):
    try:
        s3.put_object(
            Bucket="silver",
            Key=key,
            Body=json.dumps(
                payload, ensure_ascii=False,
                sort_keys=True
            ).encode("utf-8"),
            ContentType="application/json",
            IfNoneMatch="*",
        )
        return True
    except ClientError as exc:
        if exc.response["Error"]["Code"] in (
            "PreconditionFailed", "412"
        ):
            return False
        raise


def create_feedback(s3, manifest):
    count = manifest["record_quarantine_count"]

    if count == 0:
        return {"status": "NOT_REQUIRED"}

    response = s3.get_object(
        Bucket="silver",
        Key=manifest["validation_report_key"],
    )

    body = response["Body"]

    try:
        raw = body.read(16 * 1024 * 1024 + 1)
    finally:
        body.close()

    if len(raw) > 16 * 1024 * 1024:
        raise ValueError("Validation report too large")

    if hashlib.sha256(raw).hexdigest() != (
        manifest["validation_report_sha256"]
    ):
        raise ValueError("Validation report hash mismatch")

    report = json.loads(raw)

    prefix = (
        "hospital_feedback_v1/"
        f"source={manifest['source']}/"
        f"batch_id={manifest['batch_id']}/"
        f"approval_id={manifest['approval_id']}/"
        f"attempt_id={manifest['attempt_id']}"
    )

    feedback = {
        "schema_version": 1,
        "source": manifest["source"],
        "batch_id": manifest["batch_id"],
        "approval_id": manifest["approval_id"],
        "attempt_id": manifest["attempt_id"],
        "status": "REVIEW_REQUIRED",
        "record_quarantine_count": count,
        "tables": manifest["tables"],
        "validation_report_sha256": (
            manifest["validation_report_sha256"]
        ),
        "action": (
            "Review quarantine causes before requesting "
            "source-data corrections."
        ),
    }

    key = f"{prefix}/feedback.json"
    write_once(s3, key, feedback)

    return {
        "status": "CREATED",
        "feedback_key": key,
        "feedback": feedback,
    }


def notify_hospital(s3, manifest):
    result = create_feedback(s3, manifest)

    if result["status"] == "NOT_REQUIRED":
        return result

    feedback = result["feedback"]

    recipients = json.loads(
        os.getenv("MEDHARMONIQ_HOSPITAL_EMAILS", "{}")
    )

    recipient = recipients.get(manifest["source"])
    host = os.getenv("MEDHARMONIQ_SMTP_HOST")
    username = os.getenv("MEDHARMONIQ_SMTP_USER")
    password = os.getenv("MEDHARMONIQ_SMTP_PASSWORD")
    sender = os.getenv("MEDHARMONIQ_SMTP_FROM", username)

    if not all((recipient, host, username, password, sender)):
        return {
            "status": "REPORT_ONLY",
            "feedback_key": result["feedback_key"],
        }

    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = recipient
    msg["Subject"] = "MedHarmoniQ - Data review required"

    msg.set_content(
        "Kính gửi Quý bệnh viện,\n\n"
        "Hệ thống đã hoàn thành chuẩn hóa dữ liệu.\n"
        f"Mã lô: {feedback['batch_id']}\n"
        f"Số bản ghi cần xem xét: "
        f"{feedback['record_quarantine_count']}\n\n"
        "Các bản ghi này cần được xác minh nguyên nhân. "
        "Chỉ điều chỉnh dữ liệu nguồn khi lỗi được "
        "xác nhận xuất phát từ bệnh viện.\n\n"
        "Trân trọng,\nMedHarmoniQ"
    )

    claim_key = result["feedback_key"].replace(
        "feedback.json", "email_claim.json"
    )

    sent_key = result["feedback_key"].replace(
        "feedback.json", "email_sent.json"
    )

    # Claim before SMTP to prevent duplicate delivery.
    if not write_once(s3, claim_key, {
        "status": "DELIVERY_CLAIMED"
    }):
        return {
            "status": "ALREADY_CLAIMED",
            "feedback_key": result["feedback_key"],
        }

    port = int(os.getenv("MEDHARMONIQ_SMTP_PORT", "465"))

    try:
        with smtplib.SMTP_SSL(
            host, port, timeout=15,
            context=ssl.create_default_context(),
        ) as smtp:
            smtp.login(username, password)
            smtp.send_message(msg)

        write_once(s3, sent_key, {"status": "SENT"})

    except Exception:
        return {
            "status": "DELIVERY_UNCONFIRMED",
            "feedback_key": result["feedback_key"],
        }

    return {
        "status": "SENT",
        "feedback_key": result["feedback_key"],
    }
