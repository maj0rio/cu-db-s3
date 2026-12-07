import os
from urllib.parse import urlencode

import boto3
from botocore.config import Config

BUCKET = 'docvault'
ENDPOINT = os.getenv('S3_ENDPOINT', 'http://minio:9000')
PUBLIC_ENDPOINT = os.getenv('S3_PUBLIC_ENDPOINT', 'http://localhost:9000')


def client(endpoint=ENDPOINT):
    return boto3.client(
        's3', endpoint_url=endpoint, region_name='us-east-1',
        aws_access_key_id=os.getenv('S3_ACCESS_KEY', 'minioadmin'),
        aws_secret_access_key=os.getenv('S3_SECRET_KEY', 'minioadmin'),
        config=Config(signature_version='s3v4', s3={'addressing_style': 'path'}),
    )


def original_key(owner, doc_id):
    return f'docs/{owner}/originals/{doc_id}.pdf'


def pdf_attributes(owner, filename):
    return {
        'ContentType': 'application/pdf',
        'Metadata': {'owner': owner, 'filename': filename},
        'Tagging': urlencode({'type': 'original', 'visibility': 'private'}),
    }


def objects(s3, prefix):
    for page in s3.get_paginator('list_objects_v2').paginate(Bucket=BUCKET, Prefix=prefix):
        yield from page.get('Contents', [])
