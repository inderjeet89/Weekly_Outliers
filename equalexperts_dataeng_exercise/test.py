import duckdb

SCHEMA_NAME = "blog_analysis"
DEVIATION_THRESHOLD = 0.2

con = duckdb.connect("warehouse.db")
query = f"SELECT * FROM {SCHEMA_NAME}.outlier_weeks ORDER BY Year, WeekNumber;"

res = con.execute(query).fetchall()
print(res)
con.close()
