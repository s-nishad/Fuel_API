"""One error shape for the API: a detail string, plus field messages when needed."""

from rest_framework.views import exception_handler


def api_exception_handler(exc, context):
    response = exception_handler(exc, context)
    if response is None:
        return None
    response.data = _error_body(response.data)
    return response


def _error_body(data) -> dict:
    if isinstance(data, dict) and set(data) == {"detail"}:
        return {"detail": _text(data["detail"])}
    fields = {}
    detail = "The request is invalid."
    if isinstance(data, dict):
        if "detail" in data:
            detail = _text(data["detail"])
        for key, value in data.items():
            if key == "detail":
                continue
            fields[key] = _messages(value)
    elif isinstance(data, list) and data:
        detail = _text(data[0])
    body = {"detail": detail}
    if fields:
        body["fields"] = fields
    return body


def _messages(value) -> list[str]:
    if isinstance(value, list):
        return [_text(item) for item in value]
    if isinstance(value, dict):
        return [_text(value)]
    return [_text(value)]


def _text(value) -> str:
    if isinstance(value, list):
        return _text(value[0]) if value else "The request is invalid."
    return str(value)
