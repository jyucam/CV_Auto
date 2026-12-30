from fastapi.responses import JSONResponse

CATALOG = {
    'unsupported_parameter': (400, 'invalid_request_error', 'Malformed request or unsupported parameter.'),
    'context_length_exceeded': (400, 'invalid_request_error', 'Flattened prompt exceeds the character limit.'),
    'pii_detected': (400, 'invalid_request_error', 'Redact contact information before sending this request.'),
    'invalid_api_key': (401, 'authentication_error', 'Missing or invalid local bearer token.'),
    'forbidden_origin': (403, 'permission_error', 'Request did not originate from the allowed local client.'),
    'policy_blocked': (403, 'permission_error', 'The adapter stopped for a policy check.'),
    'queue_full': (429, 'rate_limit_error', 'The adapter queue is full.'),
    'daily_cap_reached': (429, 'rate_limit_error', 'The daily upstream call cap has been reached.'),
    'upstream_rate_limited': (429, 'rate_limit_error', 'The upstream service is rate limited.'),
    'extraction_failed': (502, 'server_error', 'Could not extract a completion.'),
    'invalid_json_output': (502, 'server_error', 'Completion did not satisfy the requested JSON format.'),
    'outcome_unknown': (502, 'server_error', 'The request may have been sent. Reconcile before retrying.'),
    'bridge_unavailable': (503, 'server_error', 'The browser bridge is not available.'),
    'auth_required': (503, 'server_error', 'Sign in to the upstream service manually.'),
    'account_checkpoint': (503, 'server_error', 'An upstream account checkpoint needs human attention.'),
    'circuit_open': (503, 'server_error', 'Upstream calls are paused during cooldown.'),
    'upstream_timeout': (504, 'server_error', 'The upstream call timed out.'),
}


class ProxyError(Exception):
    def __init__(self, code: str, message: str | None = None, *, param: str | None = None,
                 retry_after: int | None = None):
        self.code, self.param, self.retry_after = code, param, retry_after
        self.status, self.type, default = CATALOG[code]
        super().__init__(message or default)

    def response(self) -> JSONResponse:
        retry = self.retry_after if self.retry_after is not None else (1 if self.status == 429 else None)
        headers = {'Retry-After': str(retry)} if retry is not None else None
        return JSONResponse({'error': {'message': str(self), 'type': self.type,
                                       'code': self.code, 'param': self.param}}, self.status, headers)
