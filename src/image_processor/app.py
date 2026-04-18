import json
import os
import time
from datetime import datetime, timezone
from io import BytesIO
from typing import Dict, Tuple
from urllib.parse import unquote_plus

import boto3
from botocore.exceptions import ClientError

s3_client = boto3.client("s3")
sqs_client = boto3.client("sqs")

SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png"}


def _json_log(level: str, message: str, **kwargs: Dict) -> None:
    payload = {
        "level": level,
        "message": message,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    payload.update(kwargs)
    print(json.dumps(payload, default=str))


def _extract_extension(key: str) -> str:
    key_lower = key.lower()
    if "." not in key_lower:
        return ""
    return key_lower[key_lower.rfind(".") :]


def is_supported_image(key: str, content_type: str) -> bool:
    extension = _extract_extension(key)
    if extension in SUPPORTED_EXTENSIONS:
        return True
    normalized = (content_type or "").lower().strip()
    return normalized in {"image/jpeg", "image/png"}


def _build_processed_key(original_key: str) -> str:
    return f"resized_{original_key}"


def resize_and_watermark(image_bytes: bytes, target_width: int, watermark_text: str) -> Tuple[bytes, str, Dict]:
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ModuleNotFoundError:
        # Local fallback path when Pillow is not available in the runtime image.
        if image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            content_type = "image/png"
            output_format = "PNG"
        elif image_bytes.startswith(b"\xff\xd8"):
            content_type = "image/jpeg"
            output_format = "JPEG"
        else:
            content_type = "application/octet-stream"
            output_format = "UNKNOWN"

        details = {
            "originalSize": None,
            "newSize": None,
            "outputFormat": output_format,
            "pillowAvailable": False,
        }
        return image_bytes, content_type, details

    with Image.open(BytesIO(image_bytes)) as source:
        source_format = (source.format or "PNG").upper()
        original_size = source.size

        if target_width <= 0:
            raise ValueError("TARGET_WIDTH must be a positive integer")

        ratio = target_width / float(source.width)
        target_height = max(int(source.height * ratio), 1)

        processed = source.convert("RGBA").resize((target_width, target_height), Image.Resampling.LANCZOS)

        overlay = Image.new("RGBA", processed.size, (255, 255, 255, 0))
        draw = ImageDraw.Draw(overlay)
        font = ImageFont.load_default()
        text_bbox = draw.textbbox((0, 0), watermark_text, font=font)
        text_width = text_bbox[2] - text_bbox[0]
        text_height = text_bbox[3] - text_bbox[1]
        margin = 8
        x = max(processed.width - text_width - margin, 0)
        y = max(processed.height - text_height - margin, 0)
        draw.text((x, y), watermark_text, fill=(255, 255, 255, 170), font=font)

        composited = Image.alpha_composite(processed, overlay)
        output = BytesIO()

        if source_format in {"JPG", "JPEG"}:
            output_format = "JPEG"
            composited.convert("RGB").save(output, format=output_format, quality=90)
            output_content_type = "image/jpeg"
        else:
            output_format = "PNG"
            composited.save(output, format=output_format)
            output_content_type = "image/png"

        details = {
            "originalSize": {"width": original_size[0], "height": original_size[1]},
            "newSize": {"width": target_width, "height": target_height},
            "outputFormat": output_format,
            "pillowAvailable": True,
        }
        return output.getvalue(), output_content_type, details


def _send_message(queue_url: str, payload: Dict) -> None:
    sqs_client.send_message(QueueUrl=queue_url, MessageBody=json.dumps(payload))


def _try_head_object(bucket: str, key: str) -> bool:
    try:
        s3_client.head_object(Bucket=bucket, Key=key)
        return True
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        if code in {"404", "NoSuchKey", "NotFound"}:
            return False
        raise


def handler(event, context):
    processed_bucket = os.environ["PROCESSED_BUCKET_NAME"]
    success_queue_url = os.environ["SQS_QUEUE_URL"]
    dlq_queue_url = os.environ["DLQ_QUEUE_URL"]
    target_width = int(os.environ.get("TARGET_WIDTH", "200"))
    watermark_text = os.environ.get("WATERMARK_TEXT", "(c) MyCompany")

    records = event.get("Records", [])
    processed_count = 0
    error_count = 0

    for record in records:
        original_key = "UNKNOWN"
        started_at = time.time()

        try:
            bucket_name = record["s3"]["bucket"]["name"]
            original_key = unquote_plus(record["s3"]["object"]["key"])

            source = s3_client.get_object(Bucket=bucket_name, Key=original_key)
            content_type = source.get("ContentType", "")
            payload = source["Body"].read()

            if not is_supported_image(original_key, content_type):
                raise ValueError(f"Unsupported image type for key '{original_key}'")

            processed_key = _build_processed_key(original_key)
            details = {}

            if _try_head_object(processed_bucket, processed_key):
                details = {
                    "originalSize": None,
                    "newSize": None,
                    "outputFormat": None,
                    "idempotentHit": True,
                }
                output_content_type = content_type or "application/octet-stream"
                _json_log("INFO", "Processed object already exists; publishing idempotent success", originalKey=original_key)
            else:
                processed_bytes, output_content_type, details = resize_and_watermark(payload, target_width, watermark_text)
                details["idempotentHit"] = False
                s3_client.put_object(
                    Bucket=processed_bucket,
                    Key=processed_key,
                    Body=processed_bytes,
                    ContentType=output_content_type,
                )

            duration_ms = int((time.time() - started_at) * 1000)
            success_payload = {
                "originalKey": original_key,
                "processedKey": processed_key,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "status": "SUCCESS",
                "processingDetails": {
                    **details,
                    "durationMs": duration_ms,
                },
            }
            _send_message(success_queue_url, success_payload)

            processed_count += 1
            _json_log(
                "INFO",
                "Image processed",
                originalKey=original_key,
                processedKey=processed_key,
                durationMs=duration_ms,
            )
        except Exception as exc:
            error_count += 1
            error_payload = {
                "originalKey": original_key,
                "errorType": type(exc).__name__,
                "errorMessage": str(exc),
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
            try:
                _send_message(dlq_queue_url, error_payload)
            except Exception as dlq_exc:
                _json_log("ERROR", "Failed sending processor error to DLQ", error=str(dlq_exc), originalKey=original_key)

            _json_log(
                "ERROR",
                "Image processing failed",
                originalKey=original_key,
                errorType=type(exc).__name__,
                errorMessage=str(exc),
            )

    return {
        "statusCode": 200,
        "body": json.dumps({
            "message": "Image processing completed",
            "processedCount": processed_count,
            "errorCount": error_count,
        }),
    }
