# DON'T add anything here; configure these values in your hosting provider's env/secrets.
import os


def _required_env(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(
            f"Missing required environment variable: {name}. "
            "Add it in your Render service environment settings."
        )
    return value


try:
    API_ID = int(_required_env("API_ID"))
except ValueError as exc:
    raise RuntimeError("API_ID must be a valid integer.") from exc

API_HASH = _required_env("API_HASH")
BOT_TOKEN = _required_env("BOT_TOKEN")
