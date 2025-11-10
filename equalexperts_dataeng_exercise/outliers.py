# equalexperts_dataeng_exercise/outliers.py
"""
Create weekly aggregation and outlier view.

This module is intentionally simple and avoids using SQL CTEs when creating the
outlier view. The test runner executes this module and then queries the view.
"""
from equalexperts_dataeng_exercise.db import get_connection, SCHEMA_NAME
import logging

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
LOG = logging.getLogger(__name__)

DEVIATION_THRESHOLD = 0.2  # 20%


def create_weekly_votes(con):
    """Create or replace weekly aggregated votes view."""
    con.execute(f"""
        CREATE OR REPLACE VIEW {SCHEMA_NAME}.weekly_votes AS
        SELECT
            CAST(date_part('year', CAST(CreationDate AS TIMESTAMP)) AS INTEGER) AS Year,
            CAST(date_part('week', CAST(CreationDate AS TIMESTAMP)) AS INTEGER) AS WeekNumber,
            COUNT(*) AS VoteCount
        FROM {SCHEMA_NAME}.votes
        GROUP BY 1, 2;
    """)
    LOG.info("Created/updated view %s.weekly_votes", SCHEMA_NAME)


def create_outlier_weeks(con):
    """
    Create outlier_weeks view by:
      1. reading the average weekly vote count into a Python float
      2. creating the view using that literal average (avoids CTEs)
    """
    # compute average (as a Python float)
    row = con.execute(f"SELECT AVG(VoteCount) FROM {SCHEMA_NAME}.weekly_votes;").fetchone()
    avg_votes = row[0] if row is not None else None

    if avg_votes is None:
        # No weekly data available: create empty view
        LOG.info("No weekly data found - creating empty outlier_weeks view.")
        con.execute(f"""
            CREATE OR REPLACE VIEW {SCHEMA_NAME}.outlier_weeks AS
            SELECT CAST(NULL AS INTEGER) AS Year,
                   CAST(NULL AS INTEGER) AS WeekNumber,
                   CAST(NULL AS INTEGER) AS VoteCount
            WHERE false;
        """)
        return

    # guard against zero average (avoid division by zero)
    if float(avg_votes) == 0.0:
        LOG.info("Average weekly votes is zero - creating empty outlier_weeks view.")
        con.execute(f"""
            CREATE OR REPLACE VIEW {SCHEMA_NAME}.outlier_weeks AS
            SELECT CAST(NULL AS INTEGER) AS Year,
                   CAST(NULL AS INTEGER) AS WeekNumber,
                   CAST(NULL AS INTEGER) AS VoteCount
            WHERE false;
        """)
        return

    avg_literal = float(avg_votes)
    LOG.info("Average weekly votes = %s", avg_literal)

    # create the view using the numeric average value (no CTE)
    con.execute(f"""
        CREATE OR REPLACE VIEW {SCHEMA_NAME}.outlier_weeks AS
        SELECT
            w.Year,
            w.WeekNumber,
            w.VoteCount
        FROM {SCHEMA_NAME}.weekly_votes w
        WHERE ABS(w.VoteCount - {avg_literal}) / {avg_literal} > {DEVIATION_THRESHOLD}
        ORDER BY w.Year, w.WeekNumber;
    """)
    LOG.info("Created/updated view %s.outlier_weeks (threshold=%s)", SCHEMA_NAME, DEVIATION_THRESHOLD)


def main():
    con = get_connection()
    try:
        create_weekly_votes(con)
        create_outlier_weeks(con)

        print("\n=== Outlier Weeks (Sorted by Year, WeekNumber) ===")
        results = con.execute(f"SELECT * FROM {SCHEMA_NAME}.outlier_weeks;").fetchall()
        print(f"{'Year':<6} {'WeekNumber':<12} {'VoteCount':<10}")
        print("-" * 30)
        for row in results:
            print(f"{row[0]:<6} {row[1]:<12} {row[2]:<10}")

    finally:
        con.close()


if __name__ == "__main__":
    main()
