import unittest
from types import SimpleNamespace
import pandas as pd
from sqlalchemy import text

import db_utils
import gemini_utils


class TestSQLSafetyAndDBUtils(unittest.TestCase):
    def setUp(self):
        self.df = pd.DataFrame(
            {
                "ORDERNUMBER": [10107, 10121],
                "SALES": [2871.0, 2765.9],
                "ORDERDATE": ["2/24/2003 0:00", "5/7/2003 0:00"],
                "COUNTRY": ["USA", "France"],
                "PRODUCTLINE": ["Motorcycles", "Motorcycles"],
            }
        )
        self.engine = db_utils.dataframe_to_database(self.df, "Sales")

    def test_strip_markdown_fences(self):
        fenced = "```sql\nSELECT COUNT(*) FROM Sales;\n```"
        self.assertEqual(db_utils.strip_markdown_fences(fenced), "SELECT COUNT(*) FROM Sales;")

        resp_obj = SimpleNamespace(text="```\nSELECT COUNTRY FROM Sales\n```")
        self.assertEqual(db_utils.handle_response(resp_obj), "SELECT COUNTRY FROM Sales")

    def test_validate_select_only(self):
        self.assertEqual(
            db_utils.validate_select_query("SELECT * FROM Sales WHERE COUNTRY = 'DROP;TEST';"),
            "SELECT * FROM Sales WHERE COUNTRY = 'DROP;TEST'",
        )
        for bad_sql in [
            "",
            "DROP TABLE Sales",
            "DELETE FROM Sales",
            "INSERT INTO Sales VALUES (1, 2, '2024-01-01', 'US', 'Cars')",
            "UPDATE Sales SET SALES = 0",
            "PRAGMA query_only = OFF",
            "SELECT 1; DROP TABLE Sales",
            "SELECT * FROM Sales -- comment",
            "SELECT * FROM Sales /* comment */",
        ]:
            with self.subTest(bad_sql=bad_sql):
                with self.assertRaises(ValueError):
                    db_utils.validate_select_query(bad_sql)

    def test_date_normalization_and_readonly_execution(self):
        result_df = db_utils.execute_query_df(
            self.engine,
            "SELECT ORDERNUMBER, ORDERDATE FROM Sales ORDER BY ORDERDATE ASC",
        )
        self.assertEqual(len(result_df), 2)
        self.assertEqual(result_df.iloc[0]["ORDERDATE"], "2003-02-24")
        self.assertEqual(result_df.iloc[1]["ORDERDATE"], "2003-05-07")

    def test_sqlite_authorizer_blocks_direct_writes(self):
        with self.engine.connect() as conn:
            with self.assertRaises(Exception):
                conn.execute(text("DROP TABLE Sales"))
            with self.assertRaises(Exception):
                conn.execute(text("PRAGMA query_only = OFF"))

    def test_sanitize_table_name(self):
        self.assertEqual(db_utils.sanitize_table_name("my-sales data.csv"), "my_sales_data")
        self.assertEqual(db_utils.sanitize_table_name("2026_report.csv"), "table_2026_report")


class TestGeminiUtils(unittest.TestCase):
    def test_schema_prompt_includes_types_and_distinct_values(self):
        df = pd.DataFrame(
            {
                "ORDERDATE": ["2/24/2003 0:00", "5/7/2003 0:00"],
                "COUNTRY": ["USA", "France"],
                "SALES": [2871.0, 2765.9],
            }
        )
        prompt = gemini_utils.create_table_definition_prompt(df, "Sales")
        self.assertIn("SQLite Table: Sales (2 rows)", prompt)
        self.assertIn("COUNTRY (TEXT)", prompt)
        self.assertIn("SALES (REAL)", prompt)
        self.assertIn("2003-02-24", prompt)
        self.assertIn("'France', 'USA'", prompt)

    def test_parse_sql_plan_json_and_fallback(self):
        json_resp = SimpleNamespace(
            text='{"sql": "SELECT SUM(SALES) FROM Sales", "chart_type": "none", "reasoning": "Sums sales"}'
        )
        plan = gemini_utils.parse_sql_plan(json_resp)
        self.assertEqual(plan.sql, "SELECT SUM(SALES) FROM Sales")
        self.assertEqual(plan.chart_type, "none")

        fenced_resp = SimpleNamespace(text="```sql\nSELECT COUNTRY, SUM(SALES) FROM Sales GROUP BY COUNTRY\n```")
        fallback_plan = gemini_utils.parse_sql_plan(fenced_resp)
        self.assertEqual(fallback_plan.sql, "SELECT COUNTRY, SUM(SALES) FROM Sales GROUP BY COUNTRY")

    def test_build_answer_prompt_caps_rows(self):
        df = pd.DataFrame({"ID": range(120), "VAL": range(120)})
        prompt = gemini_utils.build_answer_prompt("List rows", df)
        self.assertIn("showing first 50 of 120 rows", prompt)


if __name__ == "__main__":
    unittest.main()
