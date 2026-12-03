"""Write the OpenAPI document without a running server: `python -m pcserver.export_openapi openapi.json`."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from .app import create_app
from .config import Config


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "openapi.json")
    with tempfile.TemporaryDirectory() as tmp:
        app = create_app(Config(data_dir=Path(tmp), web_dist=None), llm_client=None, background=False)
        doc = app.openapi()
    out.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
