import logging
import sys
from pathlib import Path
import duckdb

from equalexperts_dataeng_exercise.db import get_connection, SCHEMA_NAME, TABLE_NAME

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
LOG = logging.getLogger(__name__)

# DQ settings
REQUIRED_COLUMNS = {"Id", "PostId", "VoteTypeId", "CreationDate"}
SAMPLE_ROW_LIMIT = 1000  # how many rows to sample for schema inference checks
MAX_NULL_RATIO = 0.05    # fail if required column has >5% nulls (adjustable)


def resolve_input_path(input_path: str) -> Path:
    """Resolve input file path relative to project root (parent of package)."""
    p = Path(input_path)
    if p.is_absolute() and p.exists():
        return p.resolve()
    project_root = Path(__file__).resolve().parents[1]
    candidate = (project_root / input_path).resolve()
    if candidate.exists():
        return candidate
    cwd_candidate = (Path.cwd() / input_path).resolve()
    if cwd_candidate.exists():
        return cwd_candidate
    raise FileNotFoundError(f"Input file not found. Tried:\n  {candidate}\n  {cwd_candidate}")


def pre_ingest_checks(con: duckdb.DuckDBPyConnection, data_path: Path):
    """
    Pre-ingestion checks:
      - Read a sample via read_json_auto into a temp table
      - Verify required columns exist
      - Report extra columns (e.g. UserId, BountyAmount)
      - Basic sanity: file non-empty
    Raises FileNotFoundError or ValueError on fatal checks.
    """
    if not data_path.exists():
        raise FileNotFoundError(f"Data file not found: {data_path}")

    # create a small staging sample to infer columns
    LOG.info("Running pre-ingest sample read (limit=%s) to infer columns...", SAMPLE_ROW_LIMIT)
    con.execute(f"CREATE OR REPLACE TEMP TABLE dq_sample AS SELECT * FROM read_json_auto('{data_path.as_posix()}') LIMIT {SAMPLE_ROW_LIMIT};")

    cols = [r[0] for r in con.execute("SELECT column_name FROM information_schema.columns WHERE table_name='dq_sample' ORDER BY ordinal_position;").fetchall()]
    LOG.info("Sample columns detected: %s", cols)

    if not cols:
        raise ValueError("No columns detected in sample read - input file may be empty or malformed JSON.")

    cols_set = set(cols)
    missing_required = REQUIRED_COLUMNS - cols_set
    if missing_required:
        raise ValueError(f"Missing required columns in input: {missing_required}")

    extra_cols = cols_set - REQUIRED_COLUMNS
    if extra_cols:
        LOG.warning("Extra columns detected in input (these will be preserved): %s", sorted(list(extra_cols)))

    # Quick check that sample has at least one row
    sample_count = con.execute("SELECT COUNT(*) FROM dq_sample;").fetchone()[0]
    LOG.info("Sample row count: %s", sample_count)
    if sample_count == 0:
        raise ValueError("Sample read returned zero rows — input file may be empty.")

    # drop sample table cleanup
    con.execute("DROP TABLE IF EXISTS dq_sample;")


def post_ingest_checks(con: duckdb.DuckDBPyConnection, schema: str, table: str, before_count: int):
    """
    Post ingestion checks:
      - New total count (and inserted rows)
      - Uniqueness of Id (no duplicates)
      - Null ratio checks on REQUIRED_COLUMNS
    Raises ValueError if checks fail (so pipeline can alert).
    """
    full_table = f"{schema}.{table}"
    total = con.execute(f"SELECT COUNT(*) FROM {full_table};").fetchone()[0]
    inserted = total - before_count
    LOG.info("Post-ingest: total rows=%s (inserted=%s)", total, inserted)

    # Uniqueness check on Id
    dup_query = f"""
        SELECT Id, COUNT(*) AS cnt
        FROM {full_table}
        GROUP BY Id
        HAVING COUNT(*) > 1
        LIMIT 5;
    """
    dup_rows = con.execute(dup_query).fetchall()
    if dup_rows:
        LOG.error("Duplicate Ids detected (showing up to 5): %s", dup_rows)
        raise ValueError("Data quality failure: duplicate Id values detected after ingestion.")

    # Null-ratio checks for required columns
    for col in REQUIRED_COLUMNS:
        null_count = con.execute(f"SELECT COUNT(*) FROM {full_table} WHERE \"{col}\" IS NULL;").fetchone()[0]
        col_total = total if total > 0 else 1
        null_ratio = null_count / col_total
        LOG.info("Column %s nulls=%s (ratio=%.4f)", col, null_count, null_ratio)
        if null_ratio > MAX_NULL_RATIO:
            raise ValueError(f"Data quality failure: column {col} null ratio {null_ratio:.2%} exceeds threshold {MAX_NULL_RATIO:.2%}")

    # Basic sanity: creation date range check (not in future)
    future_count = con.execute(f"SELECT COUNT(*) FROM {full_table} WHERE CAST(CreationDate AS TIMESTAMP) > current_timestamp;").fetchone()[0]
    if future_count > 0:
        LOG.warning("Found %s rows with CreationDate in the future.", future_count)
        # not necessarily fatal, but warn. If you want fatal, raise here.

    LOG.info("Post-ingest checks passed.")


def ingest_all_votes(input_path: str):
    """
    Full ingestion pipeline with DQ checks:
      - pre checks
      - ingestion (create table if missing; insert non-duplicates)
      - post checks
    """
    data_path = resolve_input_path(input_path)
    LOG.info("Reading data from %s", data_path)

    con = get_connection()  # centralized DB connection
    try:
        # Pre-ingest checks (reads sample into temp table)
        pre_ingest_checks(con, data_path)

        # Ensure schema exists (per README requirement ingestion creates schema/table)
        con.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA_NAME};")

        # Create staging and ingest
        con.execute(f"CREATE OR REPLACE TEMP TABLE staging AS SELECT * FROM read_json_auto('{data_path.as_posix()}');")

        # Determine pre-count (0 if table doesn't exist)
        exists = con.execute(
            f"SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='{SCHEMA_NAME}' AND table_name='{TABLE_NAME}';"
        ).fetchone()[0]
        before_count = 0
        if exists == 1:
            before_count = con.execute(f"SELECT COUNT(*) FROM {SCHEMA_NAME}.{TABLE_NAME};").fetchone()[0]
            LOG.info("Existing table found: %s.%s with %s rows", SCHEMA_NAME, TABLE_NAME, before_count)
        else:
            LOG.info("No existing table found; will create %s.%s from staging on first run.", SCHEMA_NAME, TABLE_NAME)

        if exists == 0:
            # Create full persistent table from staging (preserve all columns)
            con.execute(f"CREATE TABLE {SCHEMA_NAME}.{TABLE_NAME} AS SELECT * FROM staging;")
            LOG.info("Created table %s.%s from staging (first run).", SCHEMA_NAME, TABLE_NAME)
        else:
            # Insert non-duplicate rows (deduplicate by Id). Use s.* but avoid ambiguity by qualifying.
            con.execute(f"""
                INSERT INTO {SCHEMA_NAME}.{TABLE_NAME}
                SELECT DISTINCT s.*
                FROM staging s
                LEFT JOIN {SCHEMA_NAME}.{TABLE_NAME} v
                ON s.Id = v.Id
                WHERE v.Id IS NULL;
            """)
            LOG.info("Inserted non-duplicate rows from staging into %s.%s.", SCHEMA_NAME, TABLE_NAME)

        # Clean up staging
        con.execute("DROP TABLE IF EXISTS staging;")

        # Post-ingest checks
        post_ingest_checks(con, SCHEMA_NAME, TABLE_NAME, before_count)

    finally:
        con.close()


def main(argv=None):
    argv = argv or sys.argv[1:]
    if not argv:
        print("Usage: python -m equalexperts_dataeng_exercise.ingest <path-to-jsonl>")
        sys.exit(2)
    ingest_all_votes(argv[0])


if __name__ == "__main__":
    main()
