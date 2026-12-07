"""Restore a platform backup into an EMPTY database (uses DATABASE_URL and TP_DATA_DIR like the app).
    DATABASE_URL=postgresql+psycopg://... TP_DATA_DIR=/data python scripts/restore_backup.py tender-backup-YYYYMMDD-HHMMSS.zip
Add --force to restore into a database that already has rows (not recommended)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import engine  # noqa: E402
from app.services.backup import RestoreError, restore_backup  # noqa: E402

if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    try:
        out = restore_backup(Path(sys.argv[1]).read_bytes(), engine, allow_non_empty="--force" in sys.argv)
    except RestoreError as e:
        raise SystemExit(f"Restore refused: {e}")
    print(f"Restored {sum(out['tables'].values())} rows in {len(out['tables'])} tables and {out['files']} files "
          f"(backup taken {out['source_created_at']}).")
