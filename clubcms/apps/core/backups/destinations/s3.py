"""
Amazon S3 and the services that speak the same language.

Only the calls that a copy needs, signed with version 4 of the AWS signature:
https://docs.aws.amazon.com/AmazonS3/latest/API/sig-v4-header-based-auth.html
"""

import hashlib
import hmac
import logging
import re
import time
from contextlib import closing
from datetime import UTC, datetime
from urllib.parse import quote
from xml.etree.ElementTree import ParseError

import httpx
from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring

from apps.core.backups.destinations import NAME, Destination, Stored
from apps.core.backups.problems import BackupError, Problem

logger = logging.getLogger(__name__)

# A part of a large file stays in memory until it has arrived. The service takes at most
# 10,000 parts, so the limit for one file is 156 GiB.
PART = 16 * 1024 * 1024
WAITS = (1, 3, 10)  # seconds before each new attempt
TEMPORARY = (429, 500, 502, 503, 504)
LONGEST_ANSWER = 5 * 1024 * 1024  # of the lists and the errors, not of the files

PROBLEMS = {
    "InvalidAccessKeyId": Problem.REFUSED,
    "SignatureDoesNotMatch": Problem.REFUSED,
    "InvalidToken": Problem.REFUSED,
    "AccessDenied": Problem.NOT_ALLOWED,
    "AllAccessDisabled": Problem.NOT_ALLOWED,
    "NoSuchBucket": Problem.NO_BUCKET,
    "InvalidBucketName": Problem.NO_BUCKET,
    "NoSuchKey": Problem.MISSING,
    "PermanentRedirect": Problem.REGION,
    "TemporaryRedirect": Problem.REGION,
    "AuthorizationHeaderMalformed": Problem.REGION,
    "IllegalLocationConstraintException": Problem.REGION,
    "InvalidRegion": Problem.REGION,
    "RequestTimeTooSkewed": Problem.CLOCK,
    "RequestExpired": Problem.CLOCK,
    "QuotaExceeded": Problem.FULL,
    "XMinioStorageFull": Problem.FULL,
    "InsufficientStorage": Problem.FULL,
}
STATUSES = {
    401: Problem.REFUSED,
    403: Problem.NOT_ALLOWED,
    301: Problem.REGION,
    307: Problem.REGION,
    404: Problem.MISSING,
    507: Problem.FULL,
}


def signature(method, path, query, headers, payload, *, region, secret):
    """
    The names of the signed headers, and the signature.

    ``path`` and ``query`` are already encoded, ``headers`` have lower case names and
    ``payload`` is the SHA-256 of the body.
    """
    names = ";".join(sorted(headers))
    lines = [f"{name}:{headers[name].strip()}" for name in sorted(headers)]
    request = "\n".join([method, path, query, *lines, "", names, payload])
    moment = headers["x-amz-date"]
    scope = f"{moment[:8]}/{region}/s3/aws4_request"
    text = "\n".join(
        ["AWS4-HMAC-SHA256", moment, scope, hashlib.sha256(request.encode()).hexdigest()]
    )
    key = f"AWS4{secret}".encode()
    for step in (*scope.split("/"), text):
        key = hmac.new(key, step.encode(), hashlib.sha256).digest()
    return names, key.hex()


def encode_query(values):
    return "&".join(
        f"{quote(name, safe='-_.~')}={quote(str(value), safe='-_.~')}"
        for name, value in sorted(values.items())
    )


class S3(Destination):
    def __init__(
        self, *, bucket, key_id, secret, endpoint="", region="", folder="",
        timeout=60, waits=WAITS,
    ):
        self.region = region or "us-east-1"
        self.bucket = bucket
        self.key_id = key_id
        self.secret = secret
        self.folder = f"{folder.strip('/')}/" if folder.strip("/") else ""
        self.waits = waits
        if endpoint:
            # The address with the bucket in the path works at every service.
            try:
                self.base, self.root = httpx.URL(endpoint.rstrip("/")), f"/{bucket}"
            except httpx.InvalidURL as error:
                raise BackupError(Problem.UNREACHABLE, "address") from error
        elif "." in bucket:
            # The certificate of Amazon does not cover a name with dots.
            self.base, self.root = httpx.URL(f"https://s3.{self.region}.amazonaws.com"), f"/{bucket}"
        else:
            self.base = httpx.URL(f"https://{bucket}.s3.{self.region}.amazonaws.com")
            self.root = ""
        # No redirect: the signature is good for one address only.
        self.client = httpx.Client(
            timeout=httpx.Timeout(timeout, connect=min(timeout, 10)), follow_redirects=False
        )

    # ── The interface ──────────────────────────────────────────────────────

    def send(self, name, chunks, size):
        parts = self._parts(chunks, size)
        first = next(parts)
        if size <= PART:
            # The end of ``chunks`` has to come before the file exists.
            for _more in parts:
                raise ValueError(f"More than {size} bytes")
            self._call("PUT", self._key(name), body=first)
        else:
            self._send_in_parts(name, size, first, parts)

    def list(self, prefix=""):
        query = {"list-type": 2, "prefix": self.folder + prefix}
        while True:
            answer = self._xml(self._call("GET", "", query)[1])
            for item in answer.iter("Contents"):
                key, size = item.findtext("Key", ""), item.findtext("Size", "")
                if not key.startswith(self.folder) or not size.isdigit():
                    raise BackupError(Problem.ANSWER, "list")
                yield Stored(key.removeprefix(self.folder), int(size))
            following = answer.findtext("NextContinuationToken")
            if answer.findtext("IsTruncated") != "true":
                return
            if not following or following == query.get("continuation-token"):
                raise BackupError(Problem.ANSWER, "list")
            query["continuation-token"] = following

    def fetch(self, name):
        """After a network error it goes on from the byte where it stopped."""
        done, failures = 0, 0
        while True:
            try:
                with self._open("GET", self._key(name), start=done) as answer:
                    for chunk in answer.iter_raw():
                        done += len(chunk)
                        yield chunk
                return
            except httpx.TransportError as error:
                failures += 1
                if failures > len(self.waits):
                    raise BackupError(Problem.UNREACHABLE, type(error).__name__) from error
                time.sleep(self.waits[failures - 1])

    def delete(self, name):
        try:
            self._call("DELETE", self._key(name))
        except BackupError as error:
            if error.problem != Problem.MISSING:
                raise

    # ── Large files ────────────────────────────────────────────────────────

    @staticmethod
    def _parts(chunks, size):
        waiting, seen = bytearray(), 0
        for chunk in chunks:
            seen += len(chunk)
            waiting += chunk
            while len(waiting) > PART:
                yield bytes(waiting[:PART])
                del waiting[:PART]
        if seen != size:
            raise ValueError(f"{seen} bytes in place of {size}")
        yield bytes(waiting)

    def _send_in_parts(self, name, size, first, others):
        key = self._key(name)
        upload = self._xml(self._call("POST", key, {"uploads": ""})[1]).findtext("UploadId")
        if not upload:
            raise BackupError(Problem.ANSWER, "upload")
        try:
            tags, part = [], first
            while part is not None:
                query = {"partNumber": len(tags) + 1, "uploadId": upload}
                tags.append(self._call("PUT", key, query, part)[0].get("etag", ""))
                part = next(others, None)
            body = "".join(
                f"<Part><PartNumber>{number}</PartNumber><ETag>{_escape(tag)}</ETag></Part>"
                for number, tag in enumerate(tags, 1)
            )
            try:
                _headers, answer = self._call(
                    "POST", key, {"uploadId": upload},
                    f"<CompleteMultipartUpload>{body}</CompleteMultipartUpload>".encode(),
                )
            except BackupError as error:
                # The first request worked and only its answer was lost, if the file is there.
                if "NoSuchUpload" in error.detail and Stored(name, size) in self.list(name):
                    return
                raise
            # It can fail after it has answered 200.
            if self._xml(answer).tag == "Error":
                raise BackupError(Problem.ANSWER, "upload")
        except BaseException:
            # Or the parts stay there, invisible and paid for.
            try:
                self._call("DELETE", key, {"uploadId": upload})
            except BackupError:
                logger.warning("The parts of an interrupted upload are still at the service.")
            raise

    # ── Requests ───────────────────────────────────────────────────────────

    def _key(self, name):
        if not NAME.fullmatch(name):
            raise ValueError(f"Not a name of this engine: {name!r}")
        return self.folder + name

    def _open(self, method, key, query=None, body=b"", start=0):
        """
        A signed request, tried again when the service or the network has a problem. The
        body of the answer is not read yet.
        """
        for wait in (*self.waits, None):
            try:
                answer = self.client.send(
                    self._request(method, key, query, body, start), stream=True
                )
            except httpx.TransportError as error:
                if wait is None:
                    # Without the text, which can have the address of a proxy.
                    raise BackupError(Problem.UNREACHABLE, type(error).__name__) from error
            except UnicodeError as error:  # a part of the name is too long
                raise BackupError(Problem.UNREACHABLE, "address") from error
            else:
                if answer.status_code in (200, 204) and not start or answer.status_code == 206:
                    return closing(answer)
                error = self._error(answer)
                if wait is None or answer.status_code not in TEMPORARY:
                    raise error
            time.sleep(wait)
        raise AssertionError

    def _call(self, method, key, query=None, body=b""):
        """The same: the headers and the body, which has to fit in memory."""
        with self._open(method, key, query, body) as answer:
            return answer.headers, self._read(answer)

    def _request(self, method, key, query, body, start):
        path = quote(f"{self.root}/{key}", safe="/-_.~")
        text = encode_query(query or {})
        payload = hashlib.sha256(body).hexdigest()
        url = self.base.copy_with(raw_path=f"{path}?{text}".rstrip("?").encode())
        headers = {
            "host": url.netloc.decode(),
            "x-amz-content-sha256": payload,
            "x-amz-date": datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"),
        }
        if start:
            headers["range"] = f"bytes={start}-"
        names, code = signature(
            method, path, text, headers, payload, region=self.region, secret=self.secret
        )
        scope = f"{headers['x-amz-date'][:8]}/{self.region}/s3/aws4_request"
        headers["authorization"] = (
            f"AWS4-HMAC-SHA256 Credential={self.key_id}/{scope}, "
            f"SignedHeaders={names}, Signature={code}"
        )
        # Compressed on the way, the size and the resume of a file would be wrong.
        headers["accept-encoding"] = "identity"
        return self.client.build_request(method, url, headers=headers, content=body)

    # ── Answers ────────────────────────────────────────────────────────────

    @staticmethod
    def _read(answer):
        content = b""
        try:
            for chunk in answer.iter_raw():
                content += chunk
                if len(content) > LONGEST_ANSWER:
                    raise BackupError(Problem.ANSWER, "too long")
        except httpx.TransportError as error:
            raise BackupError(Problem.UNREACHABLE, type(error).__name__) from error
        return content

    @staticmethod
    def _xml(content):
        try:
            root = fromstring(content)
        except (ParseError, DefusedXmlException, ValueError) as error:
            raise BackupError(Problem.ANSWER, "not XML") from error
        for item in root.iter():  # some services leave the namespace out
            item.tag = item.tag.rpartition("}")[2]
        return root

    def _error(self, answer):
        """What the service says is wrong. Only its code goes on the page, never its text."""
        status, code = answer.status_code, ""
        try:
            code = self._xml(self._read(answer)).findtext("Code") or ""
        except BackupError:
            pass  # not every error has a body
        finally:
            answer.close()
        if not re.fullmatch(r"[A-Za-z.]{1,60}", code):
            code = ""
        unknown = Problem.UNREACHABLE if status >= 500 or status == 429 else Problem.ANSWER
        problem = PROBLEMS.get(code) or STATUSES.get(status, unknown)
        region = answer.headers.get("x-amz-bucket-region", "")
        if problem == Problem.REGION and re.fullmatch(r"[a-z0-9-]{1,40}", region):
            return BackupError(problem, region)
        return BackupError(problem, f"HTTP {status} {code}".strip())


def _escape(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
