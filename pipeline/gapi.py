"""Google OAuth, Drive and Colab MCP helpers. Standard library only.

Used in two places: the Antigravity remote environment (controller) and the
Colab runtime (worker). Never print the values this module reads.
"""
import json, os, time, urllib.error, urllib.parse, urllib.request, uuid

TOKEN_URL = os.environ.get("GP_TOKEN_URL", "https://oauth2.googleapis.com/token")
DRIVE = os.environ.get("GP_DRIVE_URL", "https://www.googleapis.com")
COLAB_MCP = os.environ.get("GP_COLAB_MCP_URL", "https://colaboratory.googleapis.com/mcp")
FOLDER = "application/vnd.google-apps.folder"
CRED_KEYS = ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN", "GCP_PROJECT_ID")
_token = {"value": None, "exp": 0}


class ApiError(RuntimeError):
    def __init__(self, status, body):
        self.status, self.body = status, body
        super().__init__(f"HTTP {status}: {body[:600]}")


class ColabError(RuntimeError):
    pass


def http(method, url, headers=None, data=None, timeout=120, tries=5):
    """Returns (headers, bytes). Retries rate limits, 5xx and dropped connections."""
    for n in range(tries):
        try:
            req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.headers, r.read()
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            if e.code == 308:  # resumable upload: chunk accepted
                return e.headers, b""
            limited = e.code == 403 and "ateLimitExceeded" in body
            if (e.code in (429, 500, 502, 503, 504) or limited) and n < tries - 1:
                time.sleep(2 ** n)
                continue
            raise ApiError(e.code, body) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if n == tries - 1:
                raise ApiError(0, f"network error: {e}") from None
            time.sleep(2 ** n)


def token():
    if _token["value"] and time.time() < _token["exp"] - 300:
        return _token["value"]
    missing = [k for k in CRED_KEYS if not os.environ.get(k)]
    if missing:
        raise SystemExit("Missing environment variables: " + ", ".join(missing))
    form = urllib.parse.urlencode({
        "client_id": os.environ["GOOGLE_CLIENT_ID"],
        "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
        "refresh_token": os.environ["GOOGLE_REFRESH_TOKEN"],
        "grant_type": "refresh_token"}).encode()
    try:
        _, body = http("POST", TOKEN_URL, {"Content-Type": "application/x-www-form-urlencoded"}, form)
    except ApiError as e:
        if "invalid_grant" in e.body:
            raise SystemExit("Google refused the refresh token (invalid_grant). Create a new one in "
                             "OAuth Playground, and check the OAuth app is 'In production'.") from None
        raise
    d = json.loads(body)
    _token.update(value=d["access_token"], exp=time.time() + int(d.get("expires_in", 3600)))
    _token["scope"] = d.get("scope", "")
    return _token["value"]


# ---------------------------------------------------------------- Drive

def _drive(method, path, params=None, body=None):
    url = f"{DRIVE}/drive/v3/{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    h = {"Authorization": "Bearer " + token()}
    data = None
    if body is not None:
        data, h["Content-Type"] = json.dumps(body).encode(), "application/json"
    _, out = http(method, url, h, data)
    return json.loads(out) if out else {}


def find(name, parent=None, folder=False):
    esc = name.replace("\\", "\\\\").replace("'", "\\'")
    q = f"name = '{esc}' and trashed = false and mimeType {'=' if folder else '!='} '{FOLDER}'"
    if parent:
        q += f" and '{parent}' in parents"
    r = _drive("GET", "files", {"q": q, "fields": "files(id,name,size,webViewLink)", "orderBy": "createdTime"})
    return r["files"][0] if r.get("files") else None


def ensure_folder(name, parent=None):
    f = find(name, parent, folder=True)
    if f:
        return f["id"]
    meta = {"name": name, "mimeType": FOLDER}
    if parent:
        meta["parents"] = [parent]
    return _drive("POST", "files", {"fields": "id"}, meta)["id"]


def upload(path_or_bytes, name, parent, mime="application/octet-stream"):
    """Create or overwrite a file by name. Resumable, in 32 MiB chunks."""
    if isinstance(path_or_bytes, bytes):
        import io
        fh, size = io.BytesIO(path_or_bytes), len(path_or_bytes)
    else:
        fh, size = open(path_or_bytes, "rb"), os.path.getsize(path_or_bytes)
    old = find(name, parent)
    url = f"{DRIVE}/upload/drive/v3/files" + (f"/{old['id']}" if old else "")
    meta = {} if old else {"name": name, "parents": [parent]}
    with fh:
        h, _ = http("PATCH" if old else "POST", url + "?uploadType=resumable&fields=id,name,webViewLink",
                    {"Authorization": "Bearer " + token(), "Content-Type": "application/json; charset=UTF-8",
                     "X-Upload-Content-Type": mime, "X-Upload-Content-Length": str(size)},
                    json.dumps(meta).encode())
        loc, pos, out = h["Location"], 0, b""
        while True:
            chunk = fh.read(32 * 1024 * 1024)
            rng = f"bytes {pos}-{pos + len(chunk) - 1}/{size}" if size else "bytes */0"
            _, out = http("PUT", loc, {"Authorization": "Bearer " + token(), "Content-Range": rng,
                                         "Content-Type": mime}, chunk, timeout=600)
            pos += len(chunk)
            if pos >= size:
                return json.loads(out)


def download(file_id, path=None):
    _, out = http("GET", f"{DRIVE}/drive/v3/files/{file_id}?alt=media",
                  {"Authorization": "Bearer " + token()}, timeout=600)
    if path is None:
        return out
    with open(path, "wb") as f:
        f.write(out)


def read_json(name, parent, default=None):
    f = find(name, parent)
    return json.loads(download(f["id"])) if f else default


def write_json(obj, name, parent):
    return upload(json.dumps(obj, indent=1, ensure_ascii=False).encode(), name, parent, "application/json")


# ---------------------------------------------------------------- Colab MCP

def colab(tool, args=None, tries=4, timeout=660):
    """Call one Colab MCP tool. Retries repeat the identical call, which is how
    the API reattaches to work already started (same requestId / executionId)."""
    payload = json.dumps({"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": "tools/call",
                          "params": {"name": tool, "arguments": args or {}}}).encode()
    for n in range(tries):
        h = {"Authorization": "Bearer " + token(), "x-goog-user-project": os.environ["GCP_PROJECT_ID"],
             "Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        try:
            rh, raw = http("POST", COLAB_MCP, h, payload, timeout=timeout, tries=1)
            text = raw.decode("utf-8", "replace")
            if "text/event-stream" in (rh.get("Content-Type") or ""):
                msgs = [json.loads(l[5:]) for l in text.splitlines() if l.startswith("data:") and l[5:].strip()]
                msg = next(m for m in reversed(msgs) if "result" in m or "error" in m)
            else:
                msg = json.loads(text)
            if "error" in msg:
                raise ColabError(json.dumps(msg["error"]))
            res = msg["result"]
            body = "\n".join(c.get("text", "") for c in res.get("content", []))
            if res.get("isError"):
                raise ColabError(body or json.dumps(res))
            if res.get("structuredContent") is not None:
                return res["structuredContent"]
            try:
                return json.loads(body) if body.strip() else {}
            except ValueError:
                return {"text": body}
        except (ColabError, ApiError, StopIteration) as e:
            again = any(s in str(e) for s in ("DEADLINE_EXCEEDED", "UNAVAILABLE", "RESOURCE_EXHAUSTED", "network error",
                                              "HTTP 429", "HTTP 500", "HTTP 502", "HTTP 503", "HTTP 504"))
            if not again or n == tries - 1:
                raise ColabError(f"{tool}: {e}") from None
            time.sleep(5 * 2 ** n)
