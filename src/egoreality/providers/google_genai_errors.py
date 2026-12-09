from egoreality.providers.base import (
    extract_provider_status_code,
    provider_error_is_retryable,
)


# Retry the generic transient INVALID_ARGUMENT response; specific validation
# rejections remain terminal.
_TRANSIENT_INVALID_ARGUMENT_MESSAGE = "Request contains an invalid argument."

GOOGLE_GENAI_ERROR_SOURCE = "google_genai"
GOOGLE_GENAI_ERROR_SOURCE_EXTRA_KEY = "provider_error_source"


def google_genai_error_is_retryable(exc: BaseException) -> bool:
    status_code = extract_provider_status_code(exc)
    if provider_error_is_retryable(exc):
        return True
    return status_code == 400 and _TRANSIENT_INVALID_ARGUMENT_MESSAGE in str(exc)
