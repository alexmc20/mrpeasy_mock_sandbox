import os


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def cors_origins() -> list[str]:
    raw = os.getenv(
        "MRPEASY_MOCK_CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173",
    )
    return [part.strip() for part in raw.split(",") if part.strip()]


API_KEY = "test-api-key"
API_SECRET = "test-api-secret"

# When False, requests without Basic Auth are accepted (typical for local UI dev).
# Set MRPEASY_MOCK_REQUIRE_AUTH=1 to match production and require credentials on every route.
REQUIRE_AUTH = _env_bool("MRPEASY_MOCK_REQUIRE_AUTH", False)
