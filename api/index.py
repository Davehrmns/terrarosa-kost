import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python_backend"))
from app import application as _wsgi_app  # noqa: E402


def app(environ, start_response):
    qs = environ.get("QUERY_STRING", "")
    if "__path=" in qs:
        params = parse_qsl(qs, keep_blank_values=True)
        rest = []
        for k, v in params:
            if k == "__path":
                environ["PATH_INFO"] = v if v.startswith("/") else "/" + v
            else:
                rest.append((k, v))
        environ["QUERY_STRING"] = urlencode(rest)
    elif environ.get("PATH_INFO", "") == "/api/index":
        environ["PATH_INFO"] = "/"
    return _wsgi_app(environ, start_response)
