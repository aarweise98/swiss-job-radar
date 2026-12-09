import os
import sys
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp(prefix="jobradar-test-")
os.environ["DATA_DIR"] = _tmp
os.environ["SECRET_KEY"] = "test-secret"
os.environ["COOKIE_SECURE"] = "false"
os.environ["SCHEDULER_ENABLED"] = "false"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
