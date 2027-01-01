"""What the adapters for HTTP APIs have in common: checking a request, and sending it once."""
import http.client
import json
import re
import unicodedata
from urllib.parse import urlsplit

from workq.backend import CallFailed, CannotBound

LOCAL_HOSTS = ("127.0.0.1", "::1", "localhost")
MTOK = 10**6


class ApiError(Exception):
    """The API answered with an error, or with something that cannot be priced."""


def check_key(key):
    """Raise ValueError for a key that cannot be sent, without repeating it."""
    # http.client puts a header it rejects into its exception, so reject a bad key first.
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]+", key):
        raise ValueError("the API key is empty or has characters that no key has")


def check_url(url):
    """Split a base URL, or raise ValueError if a key should not be sent there."""
    parts = urlsplit(url)
    if parts.username is not None or parts.password is not None or parts.query or parts.fragment:
        # Whatever is in them could be secret, and URLs are shown in messages.
        raise ValueError("the base URL must not have a user name, password, query or fragment")
    if not parts.hostname or parts.scheme not in ("http", "https"):
        raise ValueError("the base URL must start with https:// and name a host")
    if parts.scheme != "https" and parts.hostname not in LOCAL_HOSTS:
        raise ValueError("the API key must only be sent over HTTPS")
    return parts


def post(url, path, body, headers, timeout):
    """POST `body` once to `path` on the host of `url`, a split URL.

    Return the status, the headers and the answer.

    If there is no connection, nothing was sent, so that raises CallFailed. Any other exception
    comes after sending, and the call may have been billed.
    """
    kind = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    connection = kind(url.hostname, url.port, timeout=timeout)
    try:
        try:
            connection.connect()
        except OSError as error:
            raise CallFailed(f"cannot connect to {url.hostname}: {error}") from error
        # http.client neither retries nor follows redirects.
        connection.request("POST", path, body, headers)
        response = connection.getresponse()
        return response.status, response.headers, response.read()
    finally:
        connection.close()


def only(value, allowed, where):
    """Raise CannotBound if `value` is not a dict or has a field that is not in `allowed`."""
    if not isinstance(value, dict):
        raise CannotBound(f"{where} must be a dict")
    unknown = [str(name) for name in value if name not in allowed]
    if unknown:
        raise CannotBound(f"no known cost for {', '.join(unknown)} in {where}")


def listed(value, where):
    if not isinstance(value, list):
        raise CannotBound(f"{where} must be a list")
    return value


def most_text_tokens(body):
    """The bytes of a JSON body, or of its text in compatibility form if that is longer.

    Some tokenizers normalize text first, and a few characters then become many.
    """
    text = unicodedata.normalize("NFKC", json.dumps(json.loads(body), ensure_ascii=False))
    return max(len(body), len(text.encode(errors="surrogatepass")))
