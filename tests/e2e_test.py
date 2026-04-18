import os
import time
from io import BytesIO

import boto3
from PIL import Image


def create_session():
    endpoint_url = os.environ.get("AWS_ENDPOINT_URL")
    region = os.environ.get("AWS_REGION", "us-east-1")
    kwargs = {"region_name": region}
    if endpoint_url:
        kwargs["endpoint_url"] = endpoint_url

    s3 = boto3.client("s3", **kwargs)
    ddb = boto3.resource("dynamodb", **kwargs)
    return s3, ddb


def generate_test_image_bytes(width=600, height=400):
    image = Image.new("RGB", (width, height), color=(12, 99, 161))
    out = BytesIO()
    image.save(out, format="JPEG")
    return out.getvalue()


def wait_for_processed_object(s3, bucket, key, timeout_seconds=60):
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        try:
            s3.head_object(Bucket=bucket, Key=key)
            return True
        except Exception:
            time.sleep(2)
    return False


def wait_for_metadata_item(table, original_key, timeout_seconds=60):
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        response = table.get_item(Key={"originalKey": original_key})
        if "Item" in response:
            return response["Item"]
        time.sleep(2)
    return None


def main():
    unique_id = os.environ.get("UNIQUE_ID", "localdev")
    input_bucket = os.environ.get("INPUT_BUCKET_NAME", f"input-image-bucket-{unique_id}")
    processed_bucket = os.environ.get("PROCESSED_BUCKET_NAME", f"processed-image-bucket-{unique_id}")
    table_name = os.environ.get("DYNAMODB_TABLE_NAME", "ImageMetadataTable")

    s3, ddb = create_session()
    table = ddb.Table(table_name)

    original_key = f"e2e-test-{int(time.time())}.jpg"
    processed_key = f"resized_{original_key}"

    print("Uploading test image...")
    s3.put_object(
        Bucket=input_bucket,
        Key=original_key,
        Body=generate_test_image_bytes(),
        ContentType="image/jpeg",
    )

    print("Waiting for processed image...")
    if not wait_for_processed_object(s3, processed_bucket, processed_key):
        raise RuntimeError("Processed image was not created in time")

    print("Waiting for DynamoDB metadata entry...")
    item = wait_for_metadata_item(table, original_key)
    if not item:
        raise RuntimeError("Metadata item was not created in DynamoDB")

    if item.get("status") != "SUCCESS":
        raise RuntimeError(f"Unexpected status in DynamoDB item: {item.get('status')}")

    print("E2E test passed")
    print({
        "originalKey": original_key,
        "processedKey": processed_key,
        "tableItem": item,
    })


if __name__ == "__main__":
    main()
