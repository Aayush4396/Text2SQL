import re
import sqlite3
import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

FORBIDDEN_SQL_KEYWORDS = (
    "INSERT",
    "UPDATE",
    "DELETE",
    "DROP",
    "ALTER",
    "CREATE",
    "REPLACE",
    "TRUNCATE",
    "ATTACH",
    "DETACH",
    "PRAGMA",
    "VACUUM",
    "REINDEX",
)

_FENCE_PATTERN = re.compile(
    r"```(?:sql|sqlite|sqlite3)?\s*([\s\S]*?)```",
    re.IGNORECASE,
)
_QUOTED_LITERALS_PATTERN = re.compile(r"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"")
_FORBIDDEN_PATTERN = re.compile(
    r"\b(" + "|".join(FORBIDDEN_SQL_KEYWORDS) + r")\b",
    re.IGNORECASE,
)

_ALLOWED_AUTHORIZER_ACTIONS = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    getattr(sqlite3, "SQLITE_RECURSIVE", 33),
}


def _readonly_authorizer(action, arg1, arg2, db_name, trigger_name):
    """SQLite C-level authorizer permitting only read-only SELECT operations."""
    if action in _ALLOWED_AUTHORIZER_ACTIONS:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_PRAGMA:
        if (arg1 or "").lower() == "query_only" and (
            arg2 is None or str(arg2).upper() in ("ON", "1", "TRUE")
        ):
            return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def normalize_dataframe_dates(df):
    """Normalize date-like string columns into ISO YYYY-MM-DD (or ISO datetime) strings."""
    normalized = df.copy()
    for col in normalized.columns:
        if not ("date" in str(col).lower() or "time" in str(col).lower()):
            continue
        if not (
            pd.api.types.is_object_dtype(normalized[col])
            or pd.api.types.is_string_dtype(normalized[col])
        ):
            continue

        non_null = normalized[col].dropna()
        if non_null.empty:
            continue

        parsed = pd.to_datetime(non_null, errors="coerce")
        if parsed.notna().mean() < 0.8:
            continue

        full_parsed = pd.to_datetime(normalized[col], errors="coerce")
        has_time = (
            (full_parsed.dropna().dt.hour != 0).any()
            or (full_parsed.dropna().dt.minute != 0).any()
            or (full_parsed.dropna().dt.second != 0).any()
        )
        fmt = "%Y-%m-%d %H:%M:%S" if has_time else "%Y-%m-%d"
        normalized[col] = full_parsed.dt.strftime(fmt)
    return normalized


def sanitize_table_name(name):
    """Convert an arbitrary filename or label into a safe SQLite identifier."""
    stem = re.sub(r"\.[^.]+$", "", str(name or "").strip())
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", stem).strip("_")
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"table_{cleaned}" if cleaned else "Sales"
    return cleaned


def dataframe_to_database(df, table_name):
    """Convert a pandas DataFrame into a read-only in-memory SQLite database.

    Args:
        df (pd.DataFrame): DataFrame to load into SQLite.
        table_name (str): Name of the table within the database.

    Returns:
        Engine: SQLAlchemy Engine locked to read-only SELECT queries.
    """
    safe_df = normalize_dataframe_dates(df)
    safe_table = sanitize_table_name(table_name)

    engine = create_engine(
        "sqlite:///:memory:",
        echo=False,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    safe_df.to_sql(name=safe_table, con=engine, index=False, if_exists="replace")

    with engine.connect() as conn:
        conn.execute(text("PRAGMA query_only = ON"))
        dbapi_conn = getattr(conn.connection, "dbapi_connection", None)
        if dbapi_conn is not None and hasattr(dbapi_conn, "set_authorizer"):
            dbapi_conn.set_authorizer(_readonly_authorizer)

    return engine


def strip_markdown_fences(response):
    """Extract raw SQL text from a Gemini response or string, stripping code fences."""
    raw = response.text if hasattr(response, "text") else response
    if raw is None:
        return ""

    text_val = str(raw).strip()
    match = _FENCE_PATTERN.search(text_val)
    if match:
        text_val = match.group(1).strip()
    else:
        text_val = text_val.strip("`").strip()

    text_val = re.sub(r"^sql\s+", "", text_val, flags=re.IGNORECASE).strip()
    return text_val


def validate_select_query(query):
    """Validate that a SQL string is a single read-only SELECT statement."""
    cleaned = (query or "").strip()
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].strip()
    if not cleaned:
        raise ValueError("Generated SQL query is empty.")

    unquoted = _QUOTED_LITERALS_PATTERN.sub(" ", cleaned)
    if ";" in unquoted:
        raise ValueError("Multiple SQL statements are not allowed.")
    if "--" in unquoted or "/*" in unquoted or "*/" in unquoted:
        raise ValueError("SQL comments are not allowed.")

    first_kw = re.match(r"^\s*([A-Za-z_]+)\b", unquoted)
    if not first_kw or first_kw.group(1).upper() != "SELECT":
        raise ValueError("Only SELECT queries are allowed.")

    forbidden = _FORBIDDEN_PATTERN.search(unquoted)
    if forbidden:
        raise ValueError(
            f"Disallowed SQL keyword '{forbidden.group(1).upper()}'. Only SELECT queries are allowed."
        )

    return cleaned


def handle_response(response):
    """Extract and validate a SELECT SQL query from a Gemini response."""
    extracted = strip_markdown_fences(response)
    return validate_select_query(extracted)


def _run_readonly_select(engine, query):
    """Execute a validated SELECT query on a read-only connection and return (columns, rows)."""
    cleaned_query = validate_select_query(query)
    with engine.connect() as conn:
        conn.execute(text("PRAGMA query_only = ON"))
        result = conn.execute(text(cleaned_query))
        columns = list(result.keys())
        rows = result.fetchall()
        return columns, rows


def execute_query(engine, query):
    """Execute a validated SELECT query and return raw row tuples."""
    _, rows = _run_readonly_select(engine, query)
    return rows


def execute_query_df(engine, query):
    """Execute a validated SELECT query and return results as a pandas DataFrame."""
    columns, rows = _run_readonly_select(engine, query)
    return pd.DataFrame([tuple(r) for r in rows], columns=columns)
