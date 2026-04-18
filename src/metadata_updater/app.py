import json
import os
from datetime import datetime, timezone

import boto3

dynamodb = boto3.resource("dynamodb")
_table = None


def _json_log(level: str, message: str, **kwargs):
    payload = {
        "level": level,
        "message": message,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    payload.update(kwargs)
    print(json.dumps(payload, default=str))


def get_table():
    global _table
    if _table is None:
        _table = dynamodb.Table(os.environ["DYNAMODB_TABLE_NAME"])
    return _table


def parse_message(body: str):
    parsed = json.loads(body)
    required = {"originalKey", "processedKey", "timestamp", "status", "processingDetails"}
    missing = sorted(required - set(parsed.keys()))
    if missing:
        raise ValueError(f"Message missing required fields: {', '.join(missing)}")
    return parsed


def handler(event, context):
    table = get_table()
    failures = []
    processed_count = 0

    for record in event.get("Records", []):
        message_id = record.get("messageId", "unknown")
        try:
            payload = parse_message(record["body"])
            item = {
                "originalKey": payload["originalKey"],
                "processedKey": payload["processedKey"],
                "timestamp": payload["timestamp"],
                "status": payload["status"],
                "processingDetails": payload["processingDetails"],
            }
            table.put_item(Item=item)
            processed_count += 1
            _json_log("INFO", "Metadata persisted", originalKey=item["originalKey"])
        except Exception as exc:
            failures.append({"itemIdentifier": message_id})
            _json_log(
                "ERROR",
                "Metadata update failed",
                messageId=message_id,
                errorType=type(exc).__name__,
                errorMessage=str(exc),
            )

    return {
        "statusCode": 200,
        "body": json.dumps({"processedCount": processed_count, "failedCount": len(failures)}),
        "batchItemFailures": failures,
    }
