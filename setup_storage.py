import json
import subprocess
import tempfile
import time
from urllib.request import urlopen

from boto3.s3.transfer import TransferConfig
from botocore.exceptions import ClientError, EndpointConnectionError

from storage import BUCKET, client, original_key, pdf_attributes

PART = 5 * 1024 * 1024
COLD = 'docvault-cold'
WEBHOOK = 'arn:minio:sqs::PRIMARY:webhook'


def wait_for_bucket(s3, bucket):
    for _ in range(30):
        try:
            s3.list_buckets()
            try:
                s3.head_bucket(Bucket=bucket)
            except ClientError as error:
                if error.response['ResponseMetadata']['HTTPStatusCode'] != 404:
                    raise
                s3.create_bucket(Bucket=bucket)
            return
        except (EndpointConnectionError, ClientError) as error:
            if isinstance(error, ClientError) and error.response['ResponseMetadata']['HTTPStatusCode'] < 500:
                raise
            time.sleep(1)
    raise RuntimeError(f'MinIO не готов для {bucket}')


def mc(*args):
    result = subprocess.run(['mc', *args], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result.stdout


def configure(s3):
    wait_for_bucket(s3, BUCKET)
    wait_for_bucket(client('http://cold:9000'), COLD)
    mc('alias', 'set', 'local', 'http://minio:9000', 'minioadmin', 'minioadmin')
    if 'COLD' not in mc('ilm', 'tier', 'ls', 'local'):
        mc('ilm', 'tier', 'add', 'minio', 'local', 'COLD', '--endpoint', 'http://cold:9000',
           '--access-key', 'minioadmin', '--secret-key', 'minioadmin', '--bucket', COLD)

    s3.put_bucket_versioning(Bucket=BUCKET, VersioningConfiguration={'Status': 'Enabled'})
    s3.put_bucket_policy(Bucket=BUCKET, Policy=json.dumps({
        'Version': '2012-10-17',
        'Statement': [{'Effect': 'Allow', 'Principal': '*', 'Action': 's3:GetObject',
                       'Resource': f'arn:aws:s3:::{BUCKET}/public/*'}],
    }))
    s3.put_bucket_lifecycle_configuration(Bucket=BUCKET, LifecycleConfiguration={'Rules': [
        {'ID': 'ExpireOldVersions', 'Status': 'Enabled', 'Filter': {'Prefix': 'docs/'},
         'NoncurrentVersionExpiration': {'NoncurrentDays': 7}},
        {'ID': 'TransitionConverted', 'Status': 'Enabled',
         'Filter': {'And': {'Prefix': 'docs/', 'Tags': [{'Key': 'type', 'Value': 'converted'}]}},
         'Transitions': [{'Days': 1, 'StorageClass': 'COLD'}]},
    ]})
    s3.put_bucket_notification_configuration(Bucket=BUCKET, NotificationConfiguration={
        'QueueConfigurations': [{
            'Id': 'ConvertPDF', 'QueueArn': WEBHOOK,
            'Events': ['s3:ObjectCreated:Put', 's3:ObjectCreated:CompleteMultipartUpload'],
            'Filter': {'Key': {'FilterRules': [{'Name': 'prefix', 'Value': 'docs/'},
                                              {'Name': 'suffix', 'Value': '.pdf'}]}},
        }],
    })


def sample_pdf(text, padding=0):
    stream = f'BT /F1 14 Tf 72 720 Td ({text}) Tj ET\n'.encode() + b' ' * padding
    objects = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R '
        b'/Resources << /Font << /F1 5 0 R >> >> >>',
        f'<< /Length {len(stream)} >>\nstream\n'.encode() + stream + b'\nendstream',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    ]
    pdf = bytearray(b'%PDF-1.4\n')
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f'{number} 0 obj\n'.encode() + body + b'\nendobj\n')
    xref = len(pdf)
    pdf.extend(b'xref\n0 6\n0000000000 65535 f \n')
    for offset in offsets:
        pdf.extend(f'{offset:010d} 00000 n \n'.encode())
    pdf.extend(f'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode())
    return bytes(pdf)


def seed(s3):
    owner = 'user-12345'
    key = original_key(owner, 'contract')
    versions = s3.list_object_versions(Bucket=BUCKET, Prefix=key)
    current = [version for version in versions.get('Versions', []) if version['Key'] == key]
    for number in range(len(current) + 1, 4):
        s3.put_object(Bucket=BUCKET, Key=key, Body=sample_pdf(f'Contract v{number}'),
                      **pdf_attributes(owner, 'contract.pdf'))
    if len(current) >= 3:
        for marker in versions.get('DeleteMarkers', []):
            if marker['Key'] == key and marker['IsLatest']:
                s3.delete_object(Bucket=BUCKET, Key=key, VersionId=marker['VersionId'])
    s3.put_object(Bucket=BUCKET, Key='public/example.txt', Body=b'DocVault public example\n',
                  ContentType='text/plain')
    key = original_key(owner, 'big')
    try:
        head = s3.head_object(Bucket=BUCKET, Key=key)
    except ClientError as error:
        if error.response['ResponseMetadata']['HTTPStatusCode'] != 404:
            raise
        head = {}
    if '-' not in head.get('ETag', ''):
        with tempfile.TemporaryFile() as document:
            document.write(sample_pdf('Multipart upload', 49 * 1024 * 1024))
            document.seek(0)
            s3.upload_fileobj(document, BUCKET, key, ExtraArgs=pdf_attributes(owner, 'big.pdf'),
                              Config=TransferConfig(multipart_threshold=PART, multipart_chunksize=PART))
    url = s3.generate_presigned_url('get_object', Params={
        'Bucket': BUCKET, 'Key': original_key(owner, 'contract'),
    }, ExpiresIn=3600)
    with urlopen(url, timeout=10) as response:
        if response.read(5) != b'%PDF-':
            raise RuntimeError('Подписанная ссылка не вернула PDF')


def setup():
    s3 = client()
    configure(s3)
    seed(s3)
    print('DocVault настроен. Подписанная ссылка на contract.pdf проверена.')
