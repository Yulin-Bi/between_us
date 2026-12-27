"""Keep app initialization in tests independent of the developer's service credentials."""

import os

import pytest

from app.config import Settings, get_settings


def pytest_configure(config: pytest.Config) -> None:
    # This must run before importing app.main during collection. An autouse
    # fixture runs too late. PERF_FIXTURE_DSN is separate from app settings.
    patch = pytest.MonkeyPatch()
    config.add_cleanup(patch.undo)
    patch.setitem(Settings.model_config, "env_file", None)
    # Prevent third-party SDK imports (e.g. openjiuwen.extensions.context_evolver)
    # from re-injecting developer .env credentials into os.environ during collection.
    patch.setattr("dotenv.load_dotenv", lambda *a, **kw: False)
    for name in list(os.environ):
        if name.lower() in Settings.model_fields:
            patch.delenv(name)
    get_settings.cache_clear()
    config.add_cleanup(get_settings.cache_clear)
