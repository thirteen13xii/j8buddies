import asyncio
import contextlib
import json
import logging
import os
import sqlite3
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator, model_validator
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from storage import Store
from accounts import SESSION_COOKIE, SESSION_LIFETIME, hash_password, new_token, token_digest, verify_password

ROOT = Path(__file__).resolve().parent
PREFIX = '/j8buddies'
# These limits apply in the application even when the service is reached
# without the example reverse proxy. Keep the request limit below the proxy
# limit so the multipart parser cannot be used to fill temporary storage.
MAX_UPLOAD_FILES = 10
MAX_UPLOAD_REQUEST_BYTES = 600 * 1024 * 1024
MAX_UPLOAD_FILE_BYTES = 500 * 1024 * 1024


class Nickname(BaseModel):
    nickname: str = Field(min_length=1, max_length=24)

    @field_validator('nickname', mode='before')
    @classmethod
    def trim(cls, value):
        return value.strip() if isinstance(value, str) else value


class Resource(BaseModel):
    title: str = Field(default='', max_length=120)
    address: str = Field(default='', max_length=8000)
    note: str = Field(default='', max_length=1000)

    @field_validator('title', 'address', 'note', mode='before')
    @classmethod
    def trim(cls, value):
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode='after')
    def required_identity(self):
        if not self.title and not self.address:
            raise ValueError('请至少填写资源名称或资源地址')
        return self


class Password(BaseModel):
    password: str = Field(min_length=8, max_length=128)


class Registration(Nickname, Password):
    pass


class Login(BaseModel):
    user_id: int = Field(strict=True, gt=0)
    password: str = Field(min_length=1, max_length=128)


class Rating(BaseModel):
    user_id: int = Field(strict=True, gt=0)
    score: float = Field(ge=0, le=10, allow_inf_nan=False)
    comment: str = Field(default='', max_length=1000)

    @field_validator('score', mode='before')
    @classmethod
    def half_steps(cls, value):
        if isinstance(value, bool) or not isinstance(value, (float, int)) or not 0 <= value <= 10 or value * 2 != int(value * 2):
            raise ValueError('评分请使用 0—10 分，间隔 0.5 分')
        return value


class EventHub:
    def __init__(self):
        self.subscribers = set()

    def subscribe(self):
        queue = asyncio.Queue(maxsize=1)
        self.subscribers.add(queue)
        return queue

    def unsubscribe(self, queue):
        self.subscribers.discard(queue)

    def publish(self, revision):
        for queue in tuple(self.subscribers):
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(revision)


def identify_media(header, content_type='', filename=''):
    if header.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image', 'image/png', '.png'
    if header.startswith(b'\xff\xd8\xff'):
        return 'image', 'image/jpeg', '.jpg'
    if header.startswith((b'GIF87a', b'GIF89a')):
        return 'image', 'image/gif', '.gif'
    if header.startswith(b'RIFF') and header[8:12] == b'WEBP':
        return 'image', 'image/webp', '.webp'
    if header.startswith(b'RIFF') and header[8:12] == b'WAVE':
        return 'audio', 'audio/wav', '.wav'
    if header.startswith(b'OggS'):
        return 'audio', 'audio/ogg', '.ogg'
    if header.startswith(b'fLaC'):
        return 'audio', 'audio/flac', '.flac'
    if header.startswith(b'ID3') or (len(header) > 1 and header[0] == 255 and header[1] & 0xE0 == 0xE0):
        return 'audio', 'audio/mpeg', '.mp3'
    if len(header) > 12 and header[4:8] == b'ftyp':
        brand = header[8:12]
        if brand in (b'M4A ', b'M4B ') or (content_type.startswith('audio/') and Path(filename).suffix.lower() in ('.m4a', '.m4b', '.mp4')):
            return 'audio', 'audio/mp4', '.m4a'
        if brand == b'qt  ':
            return 'video', 'video/quicktime', '.mov'
        if brand in (b'isom', b'iso2', b'iso4', b'iso5', b'iso6', b'mp41', b'mp42', b'avc1', b'M4V ', b'dash'):
            return 'video', 'video/mp4', '.mp4'
    if header.startswith(b'\x1a\x45\xdf\xa3'):
        return ('audio', 'audio/webm', '.webm') if content_type.startswith('audio/') else ('video', 'video/webm', '.webm')
    raise HTTPException(415, '请上传 JPG/PNG/GIF/WebP 图片、常见音频，或 MP4/WebM/MOV 视频')


def create_app(data_dir: Path | None = None, seed=False):
    directory = data_dir or Path(os.environ.get('J8BUDDIES_DATA_DIR', ROOT / 'data'))
    store = Store(directory, seed=seed)
    hub = EventHub()
    app = FastAPI(title='j8buddies', docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store, app.state.hub = store, hub
    password_slots = asyncio.Semaphore(2)
    failed_logins = {}
    registration_attempts = {}

    def client_key(request):
        return request.client.host if request.client else 'unknown'

    def rate_limited(bucket, key, limit, window):
        now = time.monotonic()
        recent = [moment for moment in bucket.get(key, []) if now - moment < window]
        if len(recent) >= limit:
            bucket[key] = recent
            return True
        bucket[key] = recent + [now]
        # Keep attacker-controlled IP keys from becoming an unbounded map.
        if len(bucket) > 4096:
            oldest_key = min(bucket, key=lambda item: bucket[item][-1])
            bucket.pop(oldest_key, None)
        return False

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request, error):
        # Do not echo raw user payloads, including non-finite JSON numbers.
        return JSONResponse({'detail': [{'loc': item['loc'], 'msg': item['msg']} for item in error.errors()]}, status_code=422)

    @app.middleware('http')
    async def response_headers(request: Request, call_next):
        origin = request.headers.get('origin')
        if request.method in ('POST', 'PUT', 'PATCH', 'DELETE') and origin and urlparse(origin).netloc != request.headers.get('host'):
            return JSONResponse({'detail': '请从本站页面提交修改'}, status_code=403)
        # Reject unauthenticated uploads before Starlette parses multipart data.
        # Parsing happens before the endpoint function and can otherwise spool
        # attacker-controlled request bodies to temporary storage.
        if request.method == 'POST' and request.url.path.endswith('/previews'):
            if not current_user(request):
                return JSONResponse({'detail': '请先登录后再上传预览'}, status_code=401)
            content_length = request.headers.get('content-length')
            if content_length:
                try:
                    if int(content_length) > MAX_UPLOAD_REQUEST_BYTES:
                        return JSONResponse({'detail': '上传请求不能超过 600 MB'}, status_code=413)
                except ValueError:
                    return JSONResponse({'detail': '无效的请求大小'}, status_code=400)
            # Content-Length is optional for HTTP/1.1 chunked requests. Cap
            # those requests at the ASGI receive boundary as well, before the
            # multipart parser can spool the body to disk.
            received_bytes = 0
            original_receive = request._receive

            async def limited_receive():
                nonlocal received_bytes
                message = await original_receive()
                if message['type'] != 'http.request':
                    return message
                body = message.get('body', b'')
                remaining = MAX_UPLOAD_REQUEST_BYTES - received_bytes
                if len(body) > remaining:
                    request.state.upload_body_too_large = True
                    received_bytes += max(remaining, 0)
                    return {'type': 'http.request', 'body': body[:max(remaining, 0)], 'more_body': False}
                received_bytes += len(body)
                return message

            request.state.upload_body_too_large = False
            request._receive = limited_receive
        response = await call_next(request)
        if getattr(request.state, 'upload_body_too_large', False):
            return JSONResponse({'detail': '上传请求不能超过 600 MB'}, status_code=413)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'same-origin'
        if request.url.path.startswith(PREFIX + '/api'):
            response.headers['Cache-Control'] = 'no-store'
        return response

    def broadcast():
        hub.publish(store.revision())

    def remove_upload_file(filename):
        upload_directory = (store.directory / 'uploads').resolve()
        path = (upload_directory / filename).resolve()
        if path.parent == upload_directory:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                logging.getLogger('j8buddies').warning('A removed preview could not be cleaned up: %s', filename)

    def current_user(request):
        token = request.cookies.get(SESSION_COOKIE)
        return store.session_user(token_digest(token), int(time.time())) if token and len(token) <= 128 else None

    def authenticated(request):
        user = current_user(request)
        if not user:
            raise HTTPException(401, '请先选择扎啤并输入密码登录')
        return user

    def start_session(user_id, request, response):
        token = new_token()
        previous = request.cookies.get(SESSION_COOKIE)
        timestamp = int(time.time())
        store.create_session(token_digest(token), user_id, timestamp + SESSION_LIFETIME, timestamp, token_digest(previous) if previous else None)
        response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_LIFETIME, httponly=True, samesite='strict', secure=request.url.scheme == 'https', path=PREFIX + '/')

    def require(table, identity):
        if not store.exists(table, identity):
            raise HTTPException(404, '资源不存在' if table == 'resources' else '请先选择有效的昵称')

    @app.get('/')
    @app.get(PREFIX)
    async def home_redirect():
        return RedirectResponse(PREFIX + '/')

    @app.get(PREFIX + '/')
    async def home():
        return FileResponse(ROOT / 'static' / 'index.html', headers={'Cache-Control': 'no-cache'})

    @app.get(PREFIX + '/api/state')
    async def state(request: Request):
        user = current_user(request)
        # User names are needed to select an account, while resources and
        # their addresses, ratings, and preview metadata require a session.
        snapshot = store.state(include_resources=bool(user))
        snapshot['current_user'] = user
        return snapshot

    @app.post(PREFIX + '/api/users', status_code=201)
    async def create_user(payload: Registration, request: Request, response: Response):
        if rate_limited(registration_attempts, client_key(request), limit=5, window=3600):
            raise HTTPException(429, '注册尝试次数较多，请稍后再试')
        async with password_slots:
            stored_hash = await run_in_threadpool(hash_password, payload.password)
        try:
            user = store.create_user(payload.nickname, stored_hash)
        except sqlite3.IntegrityError:
            raise HTTPException(409, '这个扎啤已经存在，请选择它并输入密码登录，或换一个名字')
        start_session(user['id'], request, response)
        broadcast()
        return user

    @app.post(PREFIX + '/api/session')
    async def login(payload: Login, request: Request, response: Response):
        user = store.user(payload.user_id)
        if not user:
            raise HTTPException(404, '这个扎啤不存在')
        if not user['password_hash']:
            raise HTTPException(409, '这个旧扎啤还没有密码，请先设置密码')
        key = (payload.user_id, client_key(request))
        timestamp = time.monotonic()
        failures = [moment for moment in failed_logins.get(key, []) if timestamp - moment < 60]
        if len(failures) >= 8:
            raise HTTPException(429, '尝试次数较多，请一分钟后再试')
        failed_logins[key] = failures + [timestamp]
        if len(failed_logins) > 4096:
            oldest_key = min(failed_logins, key=lambda item: failed_logins[item][-1])
            failed_logins.pop(oldest_key, None)
        async with password_slots:
            valid = await run_in_threadpool(verify_password, user['password_hash'], payload.password)
        if not valid:
            raise HTTPException(401, '密码不正确，请重新输入')
        failed_logins.pop(key, None)
        start_session(user['id'], request, response)
        return {'id': user['id'], 'nickname': user['nickname']}

    @app.post(PREFIX + '/api/users/{identity}/password')
    async def claim_legacy_password(identity: int, payload: Password, request: Request, response: Response):
        require('users', identity)
        async with password_slots:
            stored_hash = await run_in_threadpool(hash_password, payload.password)
        if not store.claim_password(identity, stored_hash):
            raise HTTPException(409, '这个扎啤已设置密码，请使用密码登录')
        start_session(identity, request, response)
        broadcast()
        user = store.user(identity)
        return {'id': identity, 'nickname': user['nickname']}

    @app.delete(PREFIX + '/api/session')
    async def logout(request: Request, response: Response):
        token = request.cookies.get(SESSION_COOKIE)
        if token:
            store.revoke_session(token_digest(token))
        response.delete_cookie(SESSION_COOKIE, path=PREFIX + '/', httponly=True, samesite='strict')
        return {'ok': True}

    @app.post(PREFIX + '/api/resources', status_code=201)
    async def create_resource(payload: Resource, request: Request):
        authenticated(request)
        resource = store.create_resource(payload.title, payload.address, payload.note)
        broadcast()
        return resource

    @app.post(PREFIX + '/api/resources/{identity}/ratings')
    async def rate(identity: int, payload: Rating, request: Request):
        user = authenticated(request)
        if user['id'] != payload.user_id:
            raise HTTPException(403, '只能以当前登录的扎啤身份评分')
        require('resources', identity)
        require('users', payload.user_id)
        store.rate(identity, user['id'], payload.score, payload.comment.strip())
        broadcast()
        return {'ok': True}

    @app.delete(PREFIX + '/api/resources/{identity}')
    async def delete_resource(identity: int, request: Request):
        authenticated(request)
        try:
            filenames = store.delete_resource(identity)
        except KeyError:
            raise HTTPException(404, '这条资源已经不存在')
        # Only generated files in uploads belong to a resource. Bundled examples stay intact.
        for filename in filenames:
            remove_upload_file(filename)
        broadcast()
        return {'ok': True, 'id': identity}

    @app.delete(PREFIX + '/api/resources/{resource_id}/previews/{identity}')
    async def delete_preview(resource_id: int, identity: int, v: str, request: Request):
        authenticated(request)
        try:
            preview = store.delete_preview(resource_id, identity, v)
        except KeyError:
            raise HTTPException(404, '这份预览已被删除或更新')
        if preview['source'] == 'upload':
            remove_upload_file(preview['filename'])
        broadcast()
        return {'ok': True, 'id': identity, 'resource_id': resource_id}

    @app.post(PREFIX + '/api/resources/{identity}/previews', status_code=201)
    async def upload(identity: int, request: Request):
        authenticated(request)
        require('resources', identity)
        # Parse multipart only after authentication and with a strict file
        # count. FastAPI's automatic body parsing uses a much higher default
        # and would create temporary files before the endpoint runs.
        form = await request.form(max_files=MAX_UPLOAD_FILES, max_fields=0)
        values = form.getlist('files')
        files = [value for value in values if isinstance(value, UploadFile)]
        if not files or len(files) != len(values):
            await form.close()
            if not files:
                raise HTTPException(422, '请至少上传一个文件')
            raise HTTPException(400, '上传表单只允许使用 files 文件字段')
        if len(files) > MAX_UPLOAD_FILES:
            raise HTTPException(413, f'一次最多上传 {MAX_UPLOAD_FILES} 个文件')
        written, previews = [], []
        total_bytes = 0
        try:
            for file in files:
                header = await file.read(4096)
                kind, mime, extension = identify_media(header, file.content_type or '', file.filename or '')
                filename = uuid.uuid4().hex + extension
                path = store.directory / 'uploads' / filename
                written.append(path)
                file_bytes = len(header)
                if file_bytes > MAX_UPLOAD_FILE_BYTES:
                    raise HTTPException(413, '单个上传文件不能超过 500 MB')
                with path.open('wb') as target:
                    target.write(header)
                    while chunk := await file.read(1024 * 1024):
                        file_bytes += len(chunk)
                        total_bytes += len(chunk)
                        if file_bytes > MAX_UPLOAD_FILE_BYTES or total_bytes + len(header) > MAX_UPLOAD_REQUEST_BYTES:
                            raise HTTPException(413, '上传文件超过大小限制')
                        target.write(chunk)
                total_bytes += len(header)
                previews.append(dict(filename=filename, original_name=(file.filename or '预览')[:240], kind=kind, mime=mime))
            try:
                store.add_previews(identity, previews)
            except sqlite3.IntegrityError:
                raise HTTPException(404, '这条资源已被删除，预览未保存')
        except BaseException:
            for path in written:
                with contextlib.suppress(OSError):
                    path.unlink(missing_ok=True)
            raise
        finally:
            for file in files:
                await file.close()
        broadcast()
        return {'count': len(previews)}

    @app.get(PREFIX + '/media/{identity}')
    async def media(identity: int, request: Request, v: str | None = None):
        authenticated(request)
        preview = store.preview(identity)
        if not preview:
            raise HTTPException(404, '预览不存在')
        if v is None:
            return RedirectResponse(f"{PREFIX}/media/{identity}?v={preview['filename']}", headers={'Cache-Control': 'no-store'})
        if v != preview['filename']:
            raise HTTPException(404, '这份预览已经不存在')
        directory = ROOT / 'static' / 'demo' if preview['source'] == 'demo' else store.directory / 'uploads'
        path = directory / preview['filename']
        if not path.is_file():
            raise HTTPException(404, '找不到预览文件')
        return FileResponse(path, media_type=preview['mime'], headers={'Cache-Control': 'private, no-store'})

    @app.get(PREFIX + '/api/events')
    async def events(request: Request):
        async def stream():
            queue = hub.subscribe()
            try:
                yield 'event: update\ndata: ' + json.dumps({'revision': store.revision()}) + '\n\n'
                while not await request.is_disconnected():
                    try:
                        revision = await asyncio.wait_for(queue.get(), timeout=15)
                        yield 'event: update\ndata: ' + json.dumps({'revision': revision}) + '\n\n'
                    except asyncio.TimeoutError:
                        yield ': heartbeat\n\n'
            finally:
                hub.unsubscribe(queue)
        return StreamingResponse(stream(), media_type='text/event-stream', headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})

    app.mount(PREFIX + '/assets', StaticFiles(directory=ROOT / 'static', check_dir=False), name='assets')
    return app
