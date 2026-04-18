import json

import pytest

from src.metadata_updater import app


def test_parse_message_valid():
    payload = {
        "originalKey": "img.jpg",
        "processedKey": "resized_img.jpg",
        "timestamp": "2026-01-01T00:00:00Z",
        "status": "SUCCESS",
        "processingDetails": {"durationMs": 42},
    }
    parsed = app.parse_message(json.dumps(payload))
    assert parsed["originalKey"] == "img.jpg"


def test_parse_message_missing_fields():
    with pytest.raises(ValueError):
        app.parse_message(json.dumps({"originalKey": "img.jpg"}))


class FakeTable:
    def __init__(self):
        self.items = []

    def put_item(self, Item):
        self.items.append(Item)


def test_handler_persists_items(monkeypatch):
    table = FakeTable()
    monkeypatch.setattr(app, "get_table", lambda: table)

    event = {
        "Records": [
            {
                "messageId": "abc-123",
                "body": json.dumps(
                    {
                        "originalKey": "img.jpg",
                        "processedKey": "resized_img.jpg",
                        "timestamp": "2026-01-01T00:00:00Z",
                        "status": "SUCCESS",
                        "processingDetails": {"durationMs": 12},
                    }
                ),
            }
        ]
    }

    result = app.handler(event, None)
    assert result["batchItemFailures"] == []
    assert len(table.items) == 1
    assert table.items[0]["originalKey"] == "img.jpg"
