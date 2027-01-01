"""Run the installed `ai-fact` command the way agents and launchd do: a real process in the sandbox."""

import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

AI_FACT = shutil.which("ai-fact", path=str(Path(sys.executable).parent)) or "ai-fact"


def ai_fact(*args: str, **kw: Any) -> subprocess.CompletedProcess[str]:
    return subprocess.run([AI_FACT, *args], capture_output=True, text=True, timeout=120, check=False, **kw)
