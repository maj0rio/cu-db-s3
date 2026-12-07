import re
from urllib.parse import quote, unquote
from uuid import uuid4

from botocore.exceptions import ClientError
from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import JSONResponse

from analytics import rebuild
from storage import BUCKET, PUBLIC_ENDPOINT, client, objects, original_key, pdf_attributes

app = FastAPI(title='DocVault')
s3 = client()
signer = client(PUBLIC_ENDPOINT)


def owner(x_api_key: str | None = Header(default=None)) -> str:
    if not x_api_key or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', x_api_key):
        raise HTTPException(401, detail='INVALID_API_KEY')
    return x_api_key


@app.post('/api/v1/documents', status_code=201)
def upload(file: UploadFile = File(...), user: str = Depends(owner)):
    filename = file.filename or ''
    if (file.content_type != 'application/pdf' or not filename.lower().endswith('.pdf')
            or file.file.read(5) != b'%PDF-'):
        return JSONResponse(status_code=415, content={'error': 'UNSUPPORTED_FORMAT'})
    file.file.seek(0)
    doc_id = str(uuid4())
    s3.upload_fileobj(
        file.file, BUCKET, original_key(user, doc_id),
        ExtraArgs=pdf_attributes(user, quote(filename)),
    )
    return {'doc_id': doc_id, 'filename': filename}


@app.get('/api/v1/documents')
def list_documents(user: str = Depends(owner)):
    documents = []
    for obj in objects(s3, f'docs/{user}/originals/'):
        key = obj['Key']
        if not key.endswith('.pdf') or key.count('/') != 3:
            continue
        try:
            head = s3.head_object(Bucket=BUCKET, Key=key)
        except ClientError as error:
            if error.response['ResponseMetadata']['HTTPStatusCode'] == 404:
                continue
            raise
        documents.append({
            'doc_id': key.rsplit('/', 1)[-1].removesuffix('.pdf'),
            'filename': unquote(head['Metadata'].get('filename', key.rsplit('/', 1)[-1])),
            'size': head['ContentLength'],
            'uploaded_at': head['LastModified'].isoformat(),
        })
    return {'documents': documents}


@app.get('/api/v1/documents/{doc_id}/url')
def document_url(doc_id: str, user: str = Depends(owner)):
    key = original_key(user, doc_id)
    try:
        head = s3.head_object(Bucket=BUCKET, Key=key)
    except ClientError as error:
        if error.response['ResponseMetadata']['HTTPStatusCode'] == 404:
            raise HTTPException(404, detail='DOCUMENT_NOT_FOUND') from error
        raise
    if head['Metadata'].get('owner') != user:
        raise HTTPException(403, detail='FORBIDDEN')
    url = signer.generate_presigned_url('get_object', Params={'Bucket': BUCKET, 'Key': key}, ExpiresIn=3600)
    return {'url': url, 'expires_in': 3600}


@app.post('/api/v1/analytics/rebuild')
def rebuild_analytics(user: str = Depends(owner)):
    return {'status': 'ok', 'key': rebuild(s3)}
