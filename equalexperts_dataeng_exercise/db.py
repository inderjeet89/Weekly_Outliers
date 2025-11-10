# db.py
import duckdb
from pathlib import Path
import logging

SCHEMA_NAME = "blog_analysis"
TABLE_NAME = "votes"
DB_FILENAME = "warehouse.db"

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
LOG = logging.getLogger(__name__)

def get_db_path() -> Path:
    """
    Return the absolute path of warehouse.db in the project root.
    """
    return (Path(__file__).resolve().parents[1] / "warehouse.db").resolve()

def get_connection():
    """
    Return a DuckDB connection to the warehouse.db database.
    Creates the DB file if it doesn't already exist.
    """
    db_path = get_db_path()
    LOG.debug(f"Connecting to DuckDB at: {db_path}")
    return duckdb.connect(str(db_path))

if __name__ == "__main__":
    # Quick connectivity check
    con = get_connection()
    print("DB Path:", get_db_path())
    print("Test query:", con.execute("SELECT 1;").fetchall())
    con.close()
