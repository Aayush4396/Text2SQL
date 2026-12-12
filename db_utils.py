import re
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


def dataframe_to_database(df, table_name):
    """Convert a pandas DataFrame into a read-only in-memory SQLite database.

    Args:
        df (pd.DataFrame): DataFrame to load into SQLite.
        table_name (str): Name of the table within the database.

    Returns:
        Engine: SQLAlchemy Engine configured for read-only queries.
    """
    engine = create_engine(
        "sqlite:///:memory:",
        echo=False,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    df.to_sql(name=table_name, con=engine, index=False, if_exists="replace")
    with engine.connect() as conn:
        conn.execute(text("PRAGMA query_only = ON"))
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

    # Handle bare language prefix such as "sql\nSELECT ..."
    text_val = re.sub(r"^sql\s+", "", text_val, flags=re.IGNORECASE).strip()
    return text_val


def validate_select_query(query):
    """Validate that a SQL string is a single read-only SELECT statement.

    Args:
        query (str): SQL query string to validate.

    Returns:
        str: Normalized single SELECT SQL statement.

    Raises:
        ValueError: If the query is empty, multi-statement, contains comments,
            or attempts non-SELECT / write / DDL operations.
    """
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
    """Extract and validate a SELECT SQL query from a Gemini response.

    Args:
        response: Gemini response object or string.

    Returns:
        str: Validated SELECT SQL query.
    """
    extracted = strip_markdown_fences(response)
    return validate_select_query(extracted)


def execute_query(engine, query):
    """Execute a validated SELECT query on a read-only database connection.

    Args:
        engine: SQLAlchemy engine object.
        query (str): SQL query to execute.

    Returns:
        list: List of result rows.
    """
    cleaned_query = validate_select_query(query)
    with engine.connect() as conn:
        conn.execute(text("PRAGMA query_only = ON"))
        result = conn.execute(text(cleaned_query))
        return result.fetchall()
