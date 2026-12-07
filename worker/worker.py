#!/usr/bin/env python3
import json
import logging
import subprocess
import tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import unquote_plus, urlencode

from botocore.exceptions import ClientError
from storage import BUCKET, client

s3 = client()
logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')


def convert(key, version):
    parts = key.split('/')
    if len(parts) != 4 or parts[0] != 'docs' or parts[2] != 'originals' or not key.endswith('.pdf'):
        return
    owner, doc_id = parts[1], parts[3].removesuffix('.pdf')
    target = f'docs/{owner}/converted/text/{doc_id}.txt'
    try:
        existing = s3.head_object(Bucket=BUCKET, Key=target)
        if version and existing['Metadata'].get('source-version') == version:
            return
    except ClientError as error:
        if error.response['ResponseMetadata']['HTTPStatusCode'] != 404:
            raise

    # Запоздавшее событие не должно перезаписать текст более новой версии.
    try:
        source = s3.head_object(Bucket=BUCKET, Key=key)
    except ClientError as error:
        if error.response['ResponseMetadata']['HTTPStatusCode'] == 404:
            return
        raise
    current_version = source.get('VersionId')
    if version and version != current_version:
        return

    with tempfile.TemporaryDirectory() as directory:
        pdf = Path(directory) / 'source.pdf'
        txt = Path(directory) / 'converted.txt'
        args = {'VersionId': current_version} if current_version else None
        s3.download_file(BUCKET, key, str(pdf), ExtraArgs=args)
        subprocess.run(['pdftotext', str(pdf), str(txt)], check=True, timeout=60)
        metadata = {'owner': owner, 'source': doc_id}
        if current_version:
            metadata['source-version'] = current_version
        with txt.open('rb') as body:
            s3.put_object(
                Bucket=BUCKET, Key=target, Body=body, ContentType='text/plain',
                Metadata=metadata, Tagging=urlencode({'type': 'converted', 'visibility': 'private'}),
            )
    logging.info('Сконвертирован %s', target)


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            event = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            records = event['Records']
            if not isinstance(records, list):
                raise ValueError('Records must be an array')
        except (KeyError, TypeError, ValueError):
            self.send_error(400)
            return

        try:
            for record in records:
                if record['s3']['bucket']['name'] == BUCKET:
                    obj = record['s3']['object']
                    convert(unquote_plus(obj['key']), obj.get('versionId'))
        except subprocess.CalledProcessError:
            logging.exception('pdftotext отклонил PDF')
        except Exception:
            logging.exception('Ошибка обработки webhook')
            self.send_error(503)
            return
        self.send_response(200)
        self.end_headers()


if __name__ == '__main__':
    logging.info('Воркер слушает порт 8090')
    HTTPServer(('0.0.0.0', 8090), Handler).serve_forever()
