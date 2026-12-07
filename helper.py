#!/usr/bin/env python3
"""Команды: setup | reset | check [сценарий|all] | erasure | logs [worker|minio]"""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from botocore.exceptions import ClientError, EndpointConnectionError

from setup_storage import sample_pdf, setup
from storage import BUCKET, client, original_key, pdf_attributes


def docker(*args):
    subprocess.run(['docker', *args], check=True)


def erasure():
    s3 = client()
    owner = 'erasure-test'
    key = original_key(owner, 'test')
    pdf = sample_pdf('Erasure coding')
    upload = s3.put_object(Bucket=BUCKET, Key=key, Body=pdf,
                           **pdf_attributes(owner, 'test.pdf'))
    object_args = {'Bucket': BUCKET, 'Key': key, 'VersionId': upload['VersionId']}
    before = hashlib.md5(s3.get_object(**object_args)['Body'].read()).hexdigest()
    drive = Path('/app/drive3')
    if not (drive / '.minio.sys').is_dir():
        raise RuntimeError(f'На {drive} нет данных MinIO, проверьте монтирование')

    backup = Path(tempfile.mkdtemp(prefix='.erasure-backup-', dir='/app'))
    docker('stop', 's3-minio')
    try:
        for entry in drive.iterdir():
            entry.rename(backup / entry.name)
    finally:
        docker('start', 's3-minio')
    print(f'Данные третьего диска временно перемещены в {backup.name}')
    for _ in range(30):
        try:
            after = hashlib.md5(s3.get_object(**object_args)['Body'].read()).hexdigest()
            break
        except (ClientError, EndpointConnectionError):
            time.sleep(1)
    else:
        raise RuntimeError('Объект не прочитан после замены диска')
    print(f'MD5 до:    {before}\nMD5 после: {after}')
    if before != after:
        raise RuntimeError('Содержимое после потери диска изменилось')
    print('MATCH')
    subprocess.run(['mc', 'alias', 'set', 'local', 'http://minio:9000', 'minioadmin', 'minioadmin'], check=True)
    subprocess.run(['mc', 'admin', 'heal', '-r', 'local/docvault'], check=True)
    shutil.rmtree(backup)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['setup', 'reset', 'check', 'erasure', 'logs'])
    parser.add_argument('args', nargs='*')
    command = parser.parse_args()
    if command.command == 'setup':
        setup()
    elif command.command == 'reset':
        docker('stop', 's3-minio')
        try:
            for number in range(1, 5):
                for entry in Path(f'/app/drive{number}').iterdir():
                    if entry.is_dir() and not entry.is_symlink():
                        shutil.rmtree(entry)
                    else:
                        entry.unlink()
        finally:
            docker('start', 's3-minio')
        setup()
    elif command.command == 'check':
        scenarios = [] if command.args == ['all'] else command.args
        sys.exit(subprocess.run([sys.executable, 'check.py', *scenarios]).returncode)
    elif command.command == 'erasure':
        erasure()
    else:
        service = command.args[0] if command.args else 'worker'
        if service not in {'minio', 'worker'}:
            parser.error('logs: допустимы worker и minio')
        docker('logs', '--tail', '100', '-f', f's3-{service}')


if __name__ == '__main__':
    main()
