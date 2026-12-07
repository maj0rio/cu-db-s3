import csv
import io
import json
from datetime import datetime, timezone

from botocore.exceptions import ClientError

from storage import BUCKET, objects


def select_rows(s3, key):
    response = s3.select_object_content(
        Bucket=BUCKET, Key=key,
        Expression='SELECT s.owner, s."type", s.size_bytes FROM S3Object s',
        ExpressionType='SQL',
        InputSerialization={'CSV': {'FileHeaderInfo': 'USE'}},
        OutputSerialization={'JSON': {'RecordDelimiter': '\n'}},
    )
    events = response['Payload']
    pending = b''
    try:
        for event in events:
            if 'Records' in event:
                lines = (pending + event['Records']['Payload']).split(b'\n')
                pending = lines.pop()
                for line in lines:
                    if line.strip():
                        yield json.loads(line)
        if pending.strip():
            yield json.loads(pending)
    finally:
        events.close()


def rebuild(s3):
    key = f'analytics/{datetime.now(timezone.utc):%Y-%m-%d}/audit_report.csv'
    snapshot = io.StringIO(newline='')
    writer = csv.writer(snapshot, lineterminator='\n')
    writer.writerow(['owner', 'type', 'size_bytes'])
    for obj in objects(s3, ''):
        object_key = obj['Key']
        try:
            head = s3.head_object(Bucket=BUCKET, Key=object_key)
            version = {'VersionId': head['VersionId']} if 'VersionId' in head else {}
            tags = s3.get_object_tagging(Bucket=BUCKET, Key=object_key, **version)['TagSet']
        except ClientError as error:
            if error.response['ResponseMetadata']['HTTPStatusCode'] == 404:
                continue
            raise
        parts = object_key.split('/')
        prefix_owner = parts[1] if parts[0] == 'docs' and len(parts) > 1 else ''
        owner = head['Metadata'].get('owner', prefix_owner)
        kind = next((tag['Value'] for tag in tags if tag['Key'] == 'type'), '')
        writer.writerow([owner, kind, head['ContentLength']])

    s3.put_object(Bucket=BUCKET, Key=key, Body=snapshot.getvalue().encode(), ContentType='text/csv')
    return key
