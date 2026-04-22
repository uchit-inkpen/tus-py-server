# tus-py-server

Framework-agnostic [TUS resumable upload](https://tus.io) server for Python. Port of [tusd](https://github.com/tus/tusd).

## Features

- **Framework-agnostic core** — works with any Python web framework
- **Built-in adapters** — ASGI (Starlette, Litestar, etc.) and FastAPI
- **File-based storage** with crash recovery (offset from `stat`)
- **File-based locking** for concurrent upload safety
- **TUS extensions**: creation, creation-with-upload, termination, concatenation, creation-defer-length
- **Async hooks**: pre-create, post-finish, post-terminate

## Install

```bash
pip install tus-py-server                  # core only
pip install tus-py-server[fastapi]         # with FastAPI adapter
pip install tus-py-server[asgi]            # with ASGI adapter
```

## Quick Start — FastAPI

```python
from fastapi import FastAPI
from tus_py_server import TusConfig, TusHandler, FileStore, FileLocker
from tus_py_server.adapters.fastapi import create_tus_router

store = FileStore("/tmp/tus-uploads")
locker = FileLocker("/tmp/tus-uploads")
config = TusConfig(
    base_path="/files/tus",
    max_size=5 * 1024 * 1024 * 1024,  # 5 GB
)
handler = TusHandler(store=store, config=config, locker=locker)

app = FastAPI()
app.include_router(create_tus_router(handler), prefix="/files/tus")
```

## Quick Start — Any ASGI Framework

```python
from starlette.applications import Starlette
from tus_py_server import TusConfig, TusHandler, FileStore
from tus_py_server.adapters.asgi import TusAsgiApp

store = FileStore("/tmp/tus-uploads")
handler = TusHandler(store=store, config=TusConfig(base_path="/files/tus"))

app = Starlette()
app.mount("/files/tus", TusAsgiApp(handler))
```

## Quick Start — Custom Framework

The core handler operates on simple `TusRequest`/`TusResponse` dataclasses:

```python
from tus_py_server import TusHandler, TusConfig, FileStore
from tus_py_server.http import TusRequest, TusResponse

handler = TusHandler(store=FileStore("/tmp/uploads"), config=TusConfig())

# Convert your framework's request to TusRequest
request = TusRequest(
    method="POST",
    path="/files/tus",
    headers={"upload-length": "1024", "tus-resumable": "1.0.0"},
    body_stream=your_async_body_iterator,
)
response: TusResponse = await handler.handle(request)
# response.status_code, response.headers, response.body
```

## Hooks

```python
from tus_py_server import TusConfig, FileInfo, FileInfoChanges

async def on_upload_complete(info: FileInfo):
    print(f"Upload {info.id} complete: {info.offset} bytes")
    print(f"Filename: {info.metadata.get('filename')}")
    # Move file, push to S3, etc.

async def before_create(info: FileInfo) -> FileInfoChanges | None:
    # Validate, set custom ID, modify metadata
    if info.size > 10 * 1024 * 1024 * 1024:
        raise ValueError("Too large")
    return FileInfoChanges(id=f"custom-{info.id}")

config = TusConfig(
    post_finish_callback=on_upload_complete,
    pre_create_callback=before_create,
)
```

## Custom Storage Backend

Implement the `DataStore` and `Upload` protocols:

```python
from tus_py_server import DataStore, Upload, FileInfo

class S3Store(DataStore):
    async def new_upload(self, info: FileInfo) -> Upload:
        # Create multipart upload in S3
        ...

    async def get_upload(self, upload_id: str) -> Upload:
        # Retrieve upload state from S3/DB
        ...
```

## Architecture

```
tus_py_server/
├── handler.py          # Core TUS protocol (framework-agnostic)
├── http.py             # TusRequest / TusResponse dataclasses
├── protocols.py        # Abstract interfaces (DataStore, Upload, Locker)
├── config.py           # TusConfig with hook callbacks
├── errors.py           # TUS protocol errors
├── body_reader.py      # Async chunked body reader
├── stores/
│   ├── file.py         # File-based storage
│   └── locker.py       # File-based locking
└── adapters/
    ├── asgi.py         # Raw ASGI app adapter
    └── fastapi.py      # FastAPI APIRouter adapter
```

## License

MIT
