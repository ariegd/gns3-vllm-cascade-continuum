"""PreToolUse hook: block file edits outside tests/.

Exit code 2 blocks the tool call and shows stderr to the agent. Any other
non-zero code would let the edit through, so unexpected input also exits 2.
"""

import json
import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parents[2] / "tests"


def main():
    try:
        data = json.load(sys.stdin)
        # resolve() follows ".." and symlinks, so neither can escape tests/.
        target = Path(data.get("cwd", ""), data["tool_input"]["file_path"]).resolve()
        allowed = target.is_relative_to(TESTS_DIR)
    except Exception as error:
        print(f"Bloqueado: no se pudo comprobar la ruta ({error!r}).", file=sys.stderr)
        return 2
    if not allowed:
        print(
            f"Bloqueado: {target} está fuera de tests/. "
            "Si el fallo está en el código, explícalo en vez de arreglarlo.",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
