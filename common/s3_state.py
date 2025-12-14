import os
import json
import logging
from datetime import datetime
from typing import Optional, Set
import boto3
from botocore.exceptions import ClientError, NoCredentialsError

logger = logging.getLogger(__name__)

_BUCKET = os.getenv("LAST_RUN_S3_BUCKET")
_KEY = os.getenv("LAST_RUN_S3_KEY", "last_run.txt")
_PROCESSED_KEY = os.getenv("PROCESSED_MESSAGES_S3_KEY", "processed_messages.json")

_s3 = None
if _BUCKET:
    try:
        _s3 = boto3.client("s3")
        logger.debug("s3_state: Initialized boto3 client for bucket %s", _BUCKET)
    except Exception as e:
        logger.warning("s3_state: Unable to create S3 client – %s", e)


def _enabled() -> bool:
    return _s3 is not None and _BUCKET is not None


def read_last_run() -> Optional[str]:
    """Return ISO-string timestamp from S3 or None if not found/disabled."""
    if not _enabled():
        logger.debug("s3_state: S3 disabled (bucket/key not set). Skipping read.")
        return None

    logger.debug("s3_state: Attempting to read %s from bucket %s", _KEY, _BUCKET)
    try:
        obj = _s3.get_object(Bucket=_BUCKET, Key=_KEY)
        ts = obj["Body"].read().decode().strip() or None
        if ts:
            logger.info("s3_state: Retrieved last_run timestamp from S3: %s", ts)
        else:
            logger.info("s3_state: Object exists but empty – treating as absent")
        return ts
    except ClientError as e:
        code = e.response["Error"]["Code"]
        if code in ("NoSuchKey", "404"):
            logger.info("s3_state: %s not found in bucket %s", _KEY, _BUCKET)
            return None
        logger.warning("s3_state: ClientError while reading last_run – %s", e)
        return None
    except (NoCredentialsError, Exception) as e:
        logger.warning("s3_state: Unexpected error while reading last_run – %s", e)
        return None


def write_last_run(ts: datetime) -> bool:
    """Attempt to write ISO-string timestamp to S3.

    Returns True on success, False on failure or if disabled.
    """
    if not _enabled():
        logger.debug("s3_state: S3 disabled – skipping write of last_run")
        return False

    try:
        _s3.put_object(
            Bucket=_BUCKET,
            Key=_KEY,
            Body=ts.isoformat().encode(),
            ContentType="text/plain",
        )
        logger.info("s3_state: Successfully wrote last_run timestamp %s to s3://%s/%s", ts.isoformat(), _BUCKET, _KEY)
        return True
    except Exception as e:
        logger.warning("s3_state: Could not write last_run to S3 – %s", e)
        return False


def read_processed_messages() -> Set[str]:
    """Return set of processed message IDs from S3 or empty set if not found/disabled."""
    if not _enabled():
        logger.debug("s3_state: S3 disabled (bucket/key not set). Skipping read of processed messages.")
        return set()

    logger.debug("s3_state: Attempting to read %s from bucket %s", _PROCESSED_KEY, _BUCKET)
    try:
        obj = _s3.get_object(Bucket=_BUCKET, Key=_PROCESSED_KEY)
        content = obj["Body"].read().decode().strip()
        if content:
            data = json.loads(content)
            message_ids = set(data.get("message_ids", []))
            logger.info("s3_state: Retrieved %d processed message IDs from S3", len(message_ids))
            return message_ids
        else:
            logger.info("s3_state: Processed messages object exists but empty – treating as empty set")
            return set()
    except ClientError as e:
        code = e.response["Error"]["Code"]
        if code in ("NoSuchKey", "404"):
            logger.info("s3_state: %s not found in bucket %s", _PROCESSED_KEY, _BUCKET)
            return set()
        logger.warning("s3_state: ClientError while reading processed messages – %s", e)
        return set()
    except json.JSONDecodeError as e:
        logger.warning("s3_state: Invalid JSON in processed messages file – %s", e)
        return set()
    except (NoCredentialsError, Exception) as e:
        logger.warning("s3_state: Unexpected error while reading processed messages – %s", e)
        return set()


def write_processed_messages(message_ids: Set[str]) -> bool:
    """Attempt to write processed message IDs to S3.

    Returns True on success, False on failure or if disabled.
    """
    if not _enabled():
        logger.debug("s3_state: S3 disabled – skipping write of processed messages")
        return False

    try:
        # Keep only last 1000 message IDs to prevent file from growing too large
        message_list = list(message_ids)[-1000:]
        data = {"message_ids": message_list}
        
        _s3.put_object(
            Bucket=_BUCKET,
            Key=_PROCESSED_KEY,
            Body=json.dumps(data).encode(),
            ContentType="application/json",
        )
        logger.info("s3_state: Successfully wrote %d processed message IDs to s3://%s/%s", 
                    len(message_list), _BUCKET, _PROCESSED_KEY)
        return True
    except Exception as e:
        logger.warning("s3_state: Could not write processed messages to S3 – %s", e)
        return False
