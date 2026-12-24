import sys
from pathlib import Path

import pytest

try:  # Python 3.10 兼容
    import tomllib  # noqa: F401
except ModuleNotFoundError:  # pragma: no cover
    import tomli

    sys.modules.setdefault("tomllib", tomli)

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pixelloom import config  # noqa: E402


@pytest.fixture
def settings(tmp_path):
    s = config.load(tmp_path / "home")
    s.out_dir = tmp_path / "out" / "out"
    s.index_dir = tmp_path / "out" / ".pixelloom"
    s.ensure_dirs()
    return s
