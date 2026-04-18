import json
from io import BytesIO

import pytest
from botocore.exceptions import ClientError
from PIL import Image

from src.image_processor import app


def _generate_image_bytes(width=400, height=200, fmt="JPEG"):
    image = Image.new("RGB", (width, height), color=(220, 20, 60))
    output = BytesIO()
    image.save(output, format=fmt)
    return output.getvalue()


def test_resize_and_watermark_respects_width():
    original = _generate_image_bytes(400, 200, "JPEG")
    processed, content_type, details = app.resize_and_watermark(original, 200, "watermark")

    with Image.open(BytesIO(processed)) as output:
        assert output.width == 200
        assert output.height == 100

    assert content_type == "image/jpeg"
    assert details["originalSize"] == {"width": 400, "height": 200}
    assert details["newSize"] == {"width": 200, "height": 100}


def test_is_supported_image():
    assert app.is_supported_image("photo.jpg", "image/jpeg")
    assert app.is_supported_image("folder/photo.PNG", "")
    assert not app.is_supported_image("photo.gif", "image/gif")


class FakeS3:
    def __init__(self, content_type="image/jpeg", should_exist=False):
        self.content_type = content_type
        self.should_exist = should_exist
        self.put_calls = []

    def get_object(self, Bucket, Key):
        return {
            "ContentType": self.content_type,
            "Body": BytesIO(_generate_image_bytes()),
        }

    def head_object(self, Bucket, Key):
        if self.should_exist:
            return {"ResponseMetadata": {"HTTPStatusCode": 200}}
        raise ClientError({"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject")

    def put_object(self, **kwargs):
        self.put_calls.append(kwargs)


class FakeSQS:
    def __init__(self):
        self.messages = []

    def send_message(self, QueueUrl, MessageBody):
        self.messages.append({"QueueUrl": QueueUrl, "MessageBody": MessageBody})
        return {"MessageId": "1"}


def test_handler_success(monkeypatch):
    fake_s3 = FakeS3()
    fake_sqs = FakeSQS()
    monkeypatch.setattr(app, "s3_client", fake_s3)
    monkeypatch.setattr(app, "sqs_client", fake_sqs)

    monkeypatch.setenv("PROCESSED_BUCKET_NAME", "processed-bucket")
    monkeypatch.setenv("SQS_QUEUE_URL", "https://sqs.local/success")
    monkeypatch.setenv("DLQ_QUEUE_URL", "https://sqs.local/dlq")
    monkeypatch.setenv("TARGET_WIDTH", "200")
    monkeypatch.setenv("WATERMARK_TEXT", "wm")

    event = {
        "Records": [
            {
                "s3": {
                    "bucket": {"name": "input-bucket"},
                    "object": {"key": "sample.jpg"},
                }
            }
        ]
    }

    result = app.handler(event, None)
    body = json.loads(result["body"])

    assert body["processedCount"] == 1
    assert body["errorCount"] == 0
    assert len(fake_s3.put_calls) == 1
    assert any(m["QueueUrl"].endswith("success") for m in fake_sqs.messages)


def test_handler_unsupported_image_goes_to_dlq(monkeypatch):
    fake_s3 = FakeS3(content_type="image/gif")
    fake_sqs = FakeSQS()
    monkeypatch.setattr(app, "s3_client", fake_s3)
    monkeypatch.setattr(app, "sqs_client", fake_sqs)

    monkeypatch.setenv("PROCESSED_BUCKET_NAME", "processed-bucket")
    monkeypatch.setenv("SQS_QUEUE_URL", "https://sqs.local/success")
    monkeypatch.setenv("DLQ_QUEUE_URL", "https://sqs.local/dlq")

    event = {
        "Records": [
            {
                "s3": {
                    "bucket": {"name": "input-bucket"},
                    "object": {"key": "sample.gif"},
                }
            }
        ]
    }

    result = app.handler(event, None)
    body = json.loads(result["body"])
    assert body["errorCount"] == 1
    assert any(m["QueueUrl"].endswith("dlq") for m in fake_sqs.messages)
