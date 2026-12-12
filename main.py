# Dataset based on https://www.kaggle.com/datasets/kyanyoga/sample-sales-data

import logging
import os
import secrets

import chainlit as cl
import pandas as pd
import plotly.graph_objects as go
from dotenv import load_dotenv

import db_utils
import gemini_utils

load_dotenv()

logging.basicConfig(format="%(asctime)s - %(message)s", level=logging.INFO)
DEFAULT_CSV_PATH = "data/sales_data_sample.csv"
DEFAULT_TABLE_NAME = "Sales"
MAX_UI_TABLE_ROWS = 500
MAX_CHART_ROWS = 50

logging.info("Loading default sales dataset...")
default_df = pd.read_csv(DEFAULT_CSV_PATH)
logging.info("Default dataset shape: %s", default_df.shape)

if not gemini_utils.get_api_key():
    logging.warning("GEMINI_API_KEY (or API_KEY) is not set; chat queries will fail until configured.")

SQL_SYSTEM_INSTRUCTION = (
    "You are an expert SQLite analyst. Convert natural-language questions into valid, "
    "single-statement SQLite SELECT queries using only the provided table schema. "
    "Return structured JSON matching the response schema."
)
ANSWER_SYSTEM_INSTRUCTION = (
    "You are a concise, accurate data analyst. Summarize SQL query results clearly using only the provided rows."
)


def _create_session_chats(client):
    """Create fresh per-session async Gemini chats."""
    sql_chat = gemini_utils.create_async_chat(
        client,
        system_instruction=SQL_SYSTEM_INSTRUCTION,
        temperature=0.0,
        response_schema=gemini_utils.SQLGenerationResponse,
    )
    answer_chat = gemini_utils.create_async_chat(
        client,
        system_instruction=ANSWER_SYSTEM_INSTRUCTION,
        temperature=0.2,
    )
    return sql_chat, answer_chat


def _build_chart_element(result_df, chart_type):
    """Build an interactive Plotly chart element when results are suitable for plotting."""
    if chart_type not in ("bar", "line", "pie"):
        return None
    if len(result_df) < 2 or len(result_df.columns) < 2:
        return None

    numeric_cols = [c for c in result_df.columns if pd.api.types.is_numeric_dtype(result_df[c])]
    if not numeric_cols:
        return None

    non_numeric_cols = [c for c in result_df.columns if c not in numeric_cols]
    if non_numeric_cols:
        x_col = non_numeric_cols[0]
        y_col = numeric_cols[0]
    elif len(numeric_cols) >= 2:
        x_col = numeric_cols[0]
        y_col = numeric_cols[1]
    else:
        return None

    plot_df = result_df.head(MAX_CHART_ROWS)
    labels = plot_df[x_col].astype(str).tolist()
    values = plot_df[y_col].tolist()

    if chart_type == "bar":
        trace = go.Bar(x=labels, y=values)
    elif chart_type == "line":
        trace = go.Scatter(x=labels, y=values, mode="lines+markers")
    else:
        trace = go.Pie(labels=labels, values=values)

    fig = go.Figure(data=[trace])
    fig.update_layout(
        title=f"{y_col} by {x_col}",
        xaxis_title=str(x_col) if chart_type != "pie" else None,
        yaxis_title=str(y_col) if chart_type != "pie" else None,
        margin=dict(l=40, r=20, t=50, b=40),
    )
    return cl.Plotly(name="Chart", figure=fig, display="inline")


def _extract_csv_attachment(msg: cl.Message):
    """Return the first CSV attachment on a Chainlit message, if present."""
    for el in msg.elements or []:
        name = (getattr(el, "name", "") or "").lower()
        mime = (getattr(el, "mime", "") or "").lower()
        if (name.endswith(".csv") or mime == "text/csv") and getattr(el, "path", None):
            return el
    return None


@cl.password_auth_callback
def auth_callback(username: str, password: str):
    expected_user = os.getenv("APP_USERNAME", "").strip()
    expected_pass = os.getenv("APP_PASSWORD", "")

    if not expected_user or not expected_pass:
        logging.error("APP_USERNAME or APP_PASSWORD is not configured; denying login.")
        return None

    if secrets.compare_digest(username or "", expected_user) and secrets.compare_digest(
        password or "", expected_pass
    ):
        return cl.User(
            identifier=expected_user,
            metadata={"role": "admin", "provider": "credentials"},
        )
    return None


@cl.on_chat_start
async def chat_st():
    logging.info("Initializing per-session database and Gemini chats...")
    database = db_utils.dataframe_to_database(default_df, DEFAULT_TABLE_NAME)
    cl.user_session.set("database", database)
    cl.user_session.set("df", default_df)
    cl.user_session.set("table_name", DEFAULT_TABLE_NAME)

    try:
        client = gemini_utils.create_client()
    except RuntimeError as exc:
        logging.error("Failed to initialize Gemini client: %s", exc)
        await cl.Message(f"Configuration error: {exc}").send()
        return

    sql_chat, answer_chat = _create_session_chats(client)
    cl.user_session.set("client", client)
    cl.user_session.set("sql_chat", sql_chat)
    cl.user_session.set("answer_chat", answer_chat)


@cl.on_message
async def main(msg: cl.Message):
    client = cl.user_session.get("client")
    sql_chat = cl.user_session.get("sql_chat")
    answer_chat = cl.user_session.get("answer_chat")
    database = cl.user_session.get("database")
    active_df = cl.user_session.get("df")
    table_name = cl.user_session.get("table_name") or DEFAULT_TABLE_NAME

    if client is None or sql_chat is None or answer_chat is None or database is None or active_df is None:
        await cl.Message(
            "Session is not initialized. Please refresh or check your Gemini API key configuration."
        ).send()
        return

    csv_file = _extract_csv_attachment(msg)
    if csv_file is not None:
        try:
            uploaded_df = pd.read_csv(csv_file.path)
            if uploaded_df.empty:
                await cl.Message(f"Uploaded file `{csv_file.name}` is empty.").send()
                return
            table_name = db_utils.sanitize_table_name(csv_file.name)
            database = db_utils.dataframe_to_database(uploaded_df, table_name)
            sql_chat, answer_chat = _create_session_chats(client)
            active_df = uploaded_df

            cl.user_session.set("database", database)
            cl.user_session.set("df", active_df)
            cl.user_session.set("table_name", table_name)
            cl.user_session.set("sql_chat", sql_chat)
            cl.user_session.set("answer_chat", answer_chat)

            await cl.Message(
                f"Loaded `{csv_file.name}` into read-only table **`{table_name}`** "
                f"({len(active_df):,} rows, {len(active_df.columns)} columns)."
            ).send()
        except Exception as exc:
            logging.exception("Failed to load uploaded CSV")
            await cl.Message(f"Could not load CSV `{csv_file.name}`: {exc}").send()
            return

    user_input = (msg.content or "").strip()
    if not user_input:
        if csv_file is None:
            await cl.Message(f"Please enter a question about the `{table_name}` dataset.").send()
        return

    schema_prompt = gemini_utils.create_table_definition_prompt(active_df, table_name)

    try:
        async with cl.Step(name="SQL Query", type="tool") as step:
            step.input = user_input
            plan, result_df, attempts = await gemini_utils.generate_and_execute_sql(
                sql_chat=sql_chat,
                database=database,
                schema_prompt=schema_prompt,
                user_query=user_input,
                max_retries=2,
            )
            step.output = (
                f"```sql\n{plan.sql}\n```\n\n"
                f"{plan.reasoning}\n\n"
                f"Rows returned: **{len(result_df):,}** (attempts: {attempts})"
            )
    except Exception as exc:
        logging.exception("Error generating or executing SQL")
        await cl.Message(f"Could not answer that query safely: {exc}").send()
        return

    elements = []
    if not result_df.empty and (len(result_df) > 1 or len(result_df.columns) > 1):
        elements.append(
            cl.Dataframe(
                data=result_df.head(MAX_UI_TABLE_ROWS),
                display="inline",
                name="Query Results",
            )
        )
    chart_el = _build_chart_element(result_df, plan.chart_type)
    if chart_el is not None:
        elements.append(chart_el)

    reply = cl.Message(content="", elements=elements)
    try:
        await gemini_utils.stream_final_answer(
            answer_chat=answer_chat,
            query=user_input,
            result_df=result_df,
            on_token=reply.stream_token,
        )
        await reply.send()
    except Exception as exc:
        logging.exception("Error streaming final answer")
        await cl.Message(
            content=f"Query succeeded, but failed to stream summary: {exc}",
            elements=elements,
        ).send()
