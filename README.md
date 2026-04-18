# Serverless Image Pipeline on AWS

## Overview

This project implements an event-driven serverless image processing pipeline with:

- Amazon S3 for input and processed image storage
- AWS Lambda for processing and metadata persistence
- Amazon SQS for asynchronous workflow decoupling
- Amazon DynamoDB for metadata storage
- Dead-letter queues for robust error handling
- Localstack + Docker Compose for local development

Flow:

1. Upload image to input S3 bucket.
2. `ImageProcessorLambda` is triggered by `s3:ObjectCreated:*`.
3. Lambda validates image type (JPG/JPEG/PNG), resizes to `TARGET_WIDTH`, applies text watermark, uploads to processed bucket.
4. Lambda publishes success metadata to `ImageProcessedQueue`.
5. `MetadataUpdaterLambda` consumes the queue and stores metadata in `ImageMetadataTable`.
6. Failures are routed to dead-letter queues.

## Project Structure

```
.
├── infra/
│   └── serverless.yml
├── src/
│   ├── image_processor/
│   │   ├── app.py
│   │   ├── requirements.txt
│   │   └── tests/
│   │       └── test_processor.py
│   └── metadata_updater/
│       ├── app.py
│       ├── requirements.txt
│       └── tests/
│           └── test_updater.py
├── tests/
│   └── e2e_test.py
├── docker-compose.yml
├── .env.example
├── requirements-dev.txt
├── package.json
└── README.md
```

## AWS Resources Created

- S3 buckets:
  - `input-image-bucket-<unique_id>`
  - `processed-image-bucket-<unique_id>`
- Lambda:
  - `ImageProcessorLambda`
  - `MetadataUpdaterLambda`
- SQS queues:
  - `ImageProcessedQueue`
  - `DLQProcessorErrors`
  - `DLQProcessedMessages`
- DynamoDB:
  - `ImageMetadataTable` (PK: `originalKey`)

## Local Development Setup (Docker + Localstack)

### 1. Prerequisites

- Docker + Docker Compose
- Node.js 18+
- Python 3.10+
- AWS CLI

### 2. Start Localstack

```bash
docker-compose up -d
```

### 3. Install Dependencies

```bash
npm install
pip install -r requirements-dev.txt
```

### 4. Configure Environment

Copy `.env.example` to `.env` and adjust `UNIQUE_ID`.

PowerShell example:

```powershell
Copy-Item .env.example .env
$env:AWS_REGION="us-east-1"
$env:AWS_ACCESS_KEY_ID="test"
$env:AWS_SECRET_ACCESS_KEY="test"
$env:UNIQUE_ID="myname"
$env:TARGET_WIDTH="200"
$env:WATERMARK_TEXT="(c) MyCompany"
```

### 5. Deploy to Localstack

```bash
npm run deploy:local
```

Single-command deployment is handled by Serverless Framework using `infra/serverless.yml`.

### 6. Upload an Image (Trigger Pipeline)

```bash
aws --endpoint-url=http://localhost:4566 s3 cp ./sample.jpg s3://input-image-bucket-<unique_id>/sample.jpg
```

### 7. Verify Outputs

Check processed image:

```bash
aws --endpoint-url=http://localhost:4566 s3 ls s3://processed-image-bucket-<unique_id>/
```

Check DynamoDB metadata:

```bash
aws --endpoint-url=http://localhost:4566 dynamodb get-item \
  --table-name ImageMetadataTable \
  --key '{"originalKey":{"S":"sample.jpg"}}'
```

Inspect DLQs:

```bash
aws --endpoint-url=http://localhost:4566 sqs receive-message --queue-url http://localhost:4566/000000000000/DLQProcessorErrors
aws --endpoint-url=http://localhost:4566 sqs receive-message --queue-url http://localhost:4566/000000000000/DLQProcessedMessages
```

## Deploy to Real AWS

1. Configure credentials (`aws configure` or IAM role-based auth).
2. Export production-safe values:

```bash
export AWS_REGION=us-east-1
export UNIQUE_ID=<your-unique-id>
export TARGET_WIDTH=200
export WATERMARK_TEXT="(c) MyCompany"
```

3. Deploy:

```bash
npm run deploy:aws
```

4. Remove stack when done:

```bash
npm run remove:aws
```

## Testing

### Unit Tests

```bash
pytest src/image_processor/tests src/metadata_updater/tests -q
```

What is covered:

- Image resizing and watermark operation
- File type validation
- Message parsing and validation
- Metadata persistence logic
- Error path to processor DLQ

### End-to-End Test

Run after deployment (Localstack or AWS):

```bash
python tests/e2e_test.py
```

The script verifies:

- upload to input bucket
- processed image appears in processed bucket
- corresponding metadata item exists in DynamoDB

## Assumptions and Trade-offs

- Queue and table names are fixed for readability; bucket names include `<unique_id>` for global S3 uniqueness.
- `ImageProcessorLambda` is idempotent by checking if `resized_<original_key>` already exists before writing.
- `MetadataUpdaterLambda` handles partial SQS batch failures using `ReportBatchItemFailures`.
- Structured JSON logs are used for easier observability.
- Pillow packaging is handled via `serverless-python-requirements`.

## Security and IAM

- IAM permissions are function-specific and least-privilege:
  - processor: S3 read/write scoped to needed buckets + SQS send scoped to two queues
  - updater: SQS consume on processing queue + DynamoDB writes to one table
- No hardcoded credentials in source.

## Future Improvements

- Add Lambda Powertools for tracing/metrics and stronger structured logging.
- Add content hash-based deduplication and message idempotency keys.
- Add CloudWatch alarms for DLQ depth and Lambda error rates.
- Add architecture diagram and CI pipeline for automated deploy/test.
