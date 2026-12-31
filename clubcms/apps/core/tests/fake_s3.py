"""
A small S3 service for the tests, on a port of this computer.

It checks the signature of every request with code of its own, written from the
documentation of AWS and not shared with the client, or the two could be wrong together.
"""

import hashlib
import hmac
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock, Thread
from urllib.parse import parse_qsl, quote, unquote
from xml.sax.saxutils import escape

REGION, BUCKET = "eu-test-1", "club-copies"
KEY_ID, SECRET = "AKIDEXAMPLE", "a-secret+with/signs"


class FakeS3:
    """
    ``files`` is what the bucket holds. ``faults`` is a list of functions: each one gets
    the request and may answer in place of the service, then it returns True.
    """

    def __init__(self):
        self.files, self.uploads, self.requests, self.faults = {}, {}, [], []
        self.page = 1000
        self.lock = Lock()
        handler = type("Handler", (Handler,), {"service": self})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.server.daemon_threads = True
        Thread(target=self.server.serve_forever, args=[0.01], daemon=True).start()

    @property
    def endpoint(self):
        return f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def answer_once(self, status, code="", method="", contains=""):
        """The next request like this one gets an error."""

        def fault(request):
            if request.command != (method or request.command) or contains not in request.path:
                return False
            self.faults.remove(fault)
            request.error(status, code)
            return True

        self.faults.append(fault)

    def cut_once(self, after, contains=""):
        """The next download like this one breaks after some bytes."""

        def fault(request):
            if request.command != "GET" or contains not in request.path or "?" in request.path:
                return False
            self.faults.remove(fault)
            data = self.files[request.key]
            request.send_response(200)
            request.send_header("Content-Length", str(len(data)))
            request.end_headers()
            request.wfile.write(data[:after])
            request.close_connection = True
            return True

        self.faults.append(fault)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    wbufsize = -1  # the headers and the body together, or each answer waits 40 ms
    service = None

    def log_message(self, *_args):
        pass

    def handle_any(self):
        size = int(self.headers.get("Content-Length") or 0)
        self.body = self.rfile.read(size)
        path, _, query = self.path.partition("?")
        self.query = dict(parse_qsl(query, keep_blank_values=True))
        _, bucket, self.key = [*unquote(path).split("/", 2), ""][:3]
        with self.service.lock:
            self.service.requests.append((self.command, self.path))
            if any(fault(self) for fault in list(self.service.faults)):
                return
            problem = self.wrong_signature(path, query)
            if problem:
                self.error(403, problem)
            elif bucket != BUCKET:
                self.error(404, "NoSuchBucket")
            else:
                getattr(self, f"on_{self.command.lower()}")()

    do_GET = do_PUT = do_POST = do_DELETE = handle_any

    # ── The signature ──────────────────────────────────────────────────────

    def wrong_signature(self, path, query):
        found = re.fullmatch(
            r"AWS4-HMAC-SHA256 Credential=([^/]+)/(\d{8})/([^/]+)/s3/aws4_request, "
            r"SignedHeaders=([^,]+), Signature=([0-9a-f]{64})",
            self.headers.get("Authorization", ""),
        )
        if not found:
            return "AccessDenied"
        key_id, day, region, names, sent = found.groups()
        if key_id != KEY_ID:
            return "InvalidAccessKeyId"
        if region != REGION:
            return "AuthorizationHeaderMalformed"
        names = names.split(";")
        # Everything that changes the meaning of the request has to be signed.
        wanted = {"host", *(n.lower() for n in self.headers if n.lower().startswith("x-amz-"))}
        if not wanted <= set(names) or names != sorted(names):
            return "AccessDenied"
        if self.headers["x-amz-content-sha256"] != hashlib.sha256(self.body).hexdigest():
            return "XAmzContentSHA256Mismatch"
        pairs = sorted(parse_qsl(query, keep_blank_values=True))
        canonical = (
            f"{self.command}\n{quote(unquote(path), safe='/-_.~')}\n"
            + "&".join(f"{quote(k, safe='-_.~')}={quote(v, safe='-_.~')}" for k, v in pairs)
            + "\n"
            + "".join(f"{name}:{self.headers[name].strip()}\n" for name in names)
            + f"\n{';'.join(names)}\n{self.headers['x-amz-content-sha256']}"
        )
        text = (
            f"AWS4-HMAC-SHA256\n{self.headers['x-amz-date']}\n{day}/{REGION}/s3/aws4_request\n"
            + hashlib.sha256(canonical.encode()).hexdigest()
        )

        def mac(key, message):
            return hmac.digest(key, message.encode(), "sha256")

        key = mac(mac(mac(mac(b"AWS4" + SECRET.encode(), day), REGION), "s3"), "aws4_request")
        return "" if mac(key, text).hex() == sent else "SignatureDoesNotMatch"

    # ── Answers ────────────────────────────────────────────────────────────

    def answer(self, status, body=b"", **headers):
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def xml(self, name, inside):
        text = f'<{name} xmlns="http://s3.amazonaws.com/doc/2006-03-01/">{inside}</{name}>'
        self.answer(200, f'<?xml version="1.0" encoding="UTF-8"?>\n{text}'.encode())

    def error(self, status, code):
        text = f"<Error><Code>{code}</Code><Message>{SECRET} private text</Message></Error>"
        self.answer(status, text.encode() if code else b"")

    # ── The calls ──────────────────────────────────────────────────────────

    def on_get(self):
        files = self.service.files
        if self.key:
            data = files.get(self.key)
            if data is None:
                return self.error(404, "NoSuchKey")
            if start := self.headers.get("Range"):
                first = int(re.fullmatch(r"bytes=(\d+)-", start)[1])
                return self.answer(206, data[first:])
            return self.answer(200, data)
        assert self.query["list-type"] == "2"
        after = self.query.get("continuation-token", "")
        names = [n for n in sorted(files) if n.startswith(self.query["prefix"]) and n > after]
        names, more = names[: self.service.page], len(names) > self.service.page
        inside = "".join(
            f"<Contents><Key>{escape(n)}</Key><Size>{len(files[n])}</Size></Contents>"
            for n in names
        )
        if more:
            inside += f"<NextContinuationToken>{escape(names[-1])}</NextContinuationToken>"
        self.xml("ListBucketResult", f"<IsTruncated>{str(more).lower()}</IsTruncated>{inside}")

    def on_put(self):
        if "uploadId" in self.query:
            parts = self.service.uploads[self.query["uploadId"]]
            parts[int(self.query["partNumber"])] = self.body
        else:
            self.service.files[self.key] = self.body
        self.answer(200, ETag=f'"{hashlib.md5(self.body).hexdigest()}"')

    def on_post(self):
        if "uploads" in self.query:
            name = f"upload-{len(self.service.uploads)}+/="
            self.service.uploads[name] = {}
            return self.xml("InitiateMultipartUploadResult", f"<UploadId>{name}</UploadId>")
        if self.query["uploadId"] not in self.service.uploads:
            return self.error(404, "NoSuchUpload")
        parts = self.service.uploads.pop(self.query["uploadId"])
        tags = re.findall(r"<PartNumber>(\d+)</PartNumber><ETag>(.*?)</ETag>", self.body.decode())
        right = [
            (str(number), f'"{hashlib.md5(data).hexdigest()}"')
            for number, data in sorted(parts.items())
        ]
        if tags != right:
            return self.xml("Error", "<Code>InvalidPart</Code>")
        self.service.files[self.key] = b"".join(parts[number] for number in sorted(parts))
        self.xml("CompleteMultipartUploadResult", "<ETag>x</ETag>")

    def on_delete(self):
        if "uploadId" in self.query:
            self.service.uploads.pop(self.query["uploadId"], None)
        else:
            self.service.files.pop(self.key, None)
        self.answer(204)
