import os
from typing import Literal

from dotenv import load_dotenv
from google import genai
from google.genai import types
import pandas as pd
from pydantic import BaseModel, Field

import db_utils

load_dotenv()

DEFAULT_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
MAX_LLM_RESULT_ROWS = 50


class SQLGenerationResponse(BaseModel):
    """Structured SQL plan returned by Gemini."""

    sql: str = Field(description="Single valid SQLite SELECT query answering the question.")
    chart_type: Literal["none", "bar", "line", "pie"] = Field(
        default="none",
        description="Recommended chart type for aggregations or trends, or 'none' for scalar/detail tables.",
    )
    reasoning: str = Field(
        default="",
        description="Brief one-sentence explanation of what the query computes.",
    )


def get_api_key():
    """Return the configured Gemini API key from GEMINI_API_KEY or API_KEY."""
    return (os.getenv("GEMINI_API_KEY") or os.getenv("API_KEY") or "").strip()


def create_client():
    """Create a Google GenAI client using the environment API key."""
    api_key = get_api_key()
    if not api_key:
        raise RuntimeError(
            "Missing Gemini API key. Set GEMINI_API_KEY (or API_KEY) in your environment or .env file."
        )
    return genai.Client(api_key=api_key)


def create_async_chat(
    client,
    system_instruction=None,
    temperature=0.0,
    response_schema=None,
):
    """Create an async per-session Gemini chat instance."""
    config_kwargs = {
        "system_instruction": system_instruction,
        "temperature": temperature,
    }
    if response_schema is not None:
        config_kwargs["response_mime_type"] = "application/json"
        config_kwargs["response_schema"] = response_schema

    return client.aio.chats.create(
        model=DEFAULT_MODEL,
        config=types.GenerateContentConfig(**config_kwargs),
    )


def _sqlite_type_label(series):
    if pd.api.types.is_integer_dtype(series):
        return "INTEGER"
    if pd.api.types.is_float_dtype(series):
        return "REAL"
    return "TEXT"


def create_table_definition_prompt(df, table_name):
    """Build a rich SQLite schema prompt with types, distinct values, and sample rows."""
    safe_df = db_utils.normalize_dataframe_dates(df)
    safe_table = db_utils.sanitize_table_name(table_name)

    col_lines = []
    categorical_hints = []
    for col in safe_df.columns:
        series = safe_df[col]
        sql_type = _sqlite_type_label(series)
        col_lines.append(f"  - {col} ({sql_type})")

        non_null = series.dropna()
        nunique = non_null.nunique()
        if 1 < nunique <= 20 and (
            pd.api.types.is_object_dtype(series)
            or pd.api.types.is_string_dtype(series)
            or pd.api.types.is_integer_dtype(series)
        ):
            vals = ", ".join(repr(v) for v in sorted(non_null.unique().tolist(), key=str)[:20])
            categorical_hints.append(f"  - {col}: [{vals}]")

    sample_rows = safe_df.head(3).to_dict(orient="records")
    sample_lines = "\n".join(f"  {row}" for row in sample_rows)

    sections = [
        f"### SQLite Table: {safe_table} ({len(safe_df):,} rows)",
        "Columns:",
        "\n".join(col_lines),
    ]
    if categorical_hints:
        sections.append("Sample distinct values:")
        sections.append("\n".join(categorical_hints))
    if sample_lines:
        sections.append("Sample rows:")
        sections.append(sample_lines)

    return "\n".join(sections) + "\n"


def combine_prompts(fixed_sql_prompt, user_query):
    """Combine the rich schema prompt with the user's question."""
    return (
        f"{fixed_sql_prompt}\n"
        f"Question: {user_query}\n"
        "Generate a single SQLite SELECT query that answers the question. "
        "Date columns formatted as YYYY-MM-DD can be queried with SQLite string comparison or strftime()."
    )


def parse_sql_plan(response):
    """Parse structured JSON (or fallback text) into a SQLGenerationResponse."""
    raw = (getattr(response, "text", None) or "").strip()
    if not raw:
        raise ValueError("Empty response from Gemini.")
    try:
        return SQLGenerationResponse.model_validate_json(raw)
    except Exception:
        cleaned_sql = db_utils.strip_markdown_fences(raw)
        return SQLGenerationResponse(sql=cleaned_sql, chart_type="none", reasoning="")


async def generate_and_execute_sql(
    sql_chat,
    database,
    schema_prompt,
    user_query,
    max_retries=2,
):
    """Generate a validated SELECT query and execute it, self-correcting on errors."""
    prompt = combine_prompts(schema_prompt, user_query)
    last_error = None
    last_sql = ""

    for attempt in range(max_retries + 1):
        response = await sql_chat.send_message(prompt)
        plan = parse_sql_plan(response)
        try:
            validated_sql = db_utils.validate_select_query(plan.sql)
            last_sql = validated_sql
            result_df = db_utils.execute_query_df(database, validated_sql)
            plan = plan.model_copy(update={"sql": validated_sql})
            return plan, result_df, attempt + 1
        except Exception as exc:
            last_error = exc
            if attempt >= max_retries:
                break
            prompt = (
                f"The previous SQLite query failed with an error.\n"
                f"Previous SQL: {plan.sql}\n"
                f"Error: {exc}\n\n"
                "Fix the query and return a valid single-statement SQLite SELECT query matching the schema."
            )

    raise RuntimeError(f"SQL failed after {max_retries + 1} attempts ({last_sql}): {last_error}")


def build_answer_prompt(query, result_df):
    """Build a bounded prompt summarizing query results for natural-language streaming."""
    total_rows = len(result_df)
    preview_df = result_df.head(MAX_LLM_RESULT_ROWS)
    records = preview_df.to_dict(orient="records")
    truncation_note = (
        f" (showing first {MAX_LLM_RESULT_ROWS} of {total_rows} rows)"
        if total_rows > MAX_LLM_RESULT_ROWS
        else f" ({total_rows} row{'s' if total_rows != 1 else ''})"
    )
    return (
        "Formulate a concise, accurate answer to the user's question using ONLY the SQL query result below.\n\n"
        f"Question: {query}\n"
        f"Result{truncation_note}: {records}\n\n"
        "Guidelines:\n"
        "- If the result is empty, clearly say no matching records were found.\n"
        "- Do not invent or alter numbers. Format monetary totals in USD ($) where appropriate.\n"
        "- Keep the explanation brief; a structured interactive table is already displayed separately in the UI when multiple rows are returned."
    )


async def stream_final_answer(answer_chat, query, result_df, on_token):
    """Stream the conversational summary token-by-token via on_token callback."""
    prompt = build_answer_prompt(query, result_df)
    chunks = []
    async for chunk in await answer_chat.send_message_stream(prompt):
        text_part = getattr(chunk, "text", None) or ""
        if text_part:
            chunks.append(text_part)
            await on_token(text_part)
    return "".join(chunks).strip()
