import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import server

_db_initialized = False


class handler(server.WTLogHandler):
    def setup(self) -> None:
        global _db_initialized
        if not _db_initialized:
            server.init_db()
            _db_initialized = True
        super().setup()
