# Dataset based on https://www.kaggle.com/datasets/kyanyoga/sample-sales-data

import logging
import os
import secrets

import chainlit as cl
import pandas as pd
from dotenv import load_dotenv

import db_utils
import gemini_utils

load_dotenv()

logging.basicConfig(format="%(asctime)s - %(message)s", level=logging.INFO)
logging.info("Loading data...")
df = pd.read_csv("data/sales_data_sample.csv")
logging.info(f"Data Format: {df.shape}")

if not gemini_utils.get_api_key():
    logging.warning("GEMINI_API_KEY (or API_KEY) is not set; chat queries will fail until configured.")

SQL_SYSTEM_INSTRUCTION = (
    "You convert natural-language questions into valid single-statement SQLite SELECT queries. "
    "Return only raw SQL starting with SELECT, with no Markdown code fences or commentary."
)
ANSWER_SYSTEM_INSTRUCTION = (
    "You are a helpful data analyst assistant explaining SQL query results clearly and concisely."
)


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
    logging.info("Initializing session database and Gemini chats...")
    database = db_utils.dataframe_to_database(df, "Sales")
    cl.user_session.set("database", database)

    try:
        client = gemini_utils.create_client()
    except RuntimeError as exc:
        logging.error("Failed to initialize Gemini client: %s", exc)
        await cl.Message(f"Configuration error: {exc}").send()
        return

    sql_chat = gemini_utils.create_chat(
        client, system_instruction=SQL_SYSTEM_INSTRUCTION, temperature=0.0
    )
    answer_chat = gemini_utils.create_chat(
        client, system_instruction=ANSWER_SYSTEM_INSTRUCTION, temperature=0.2
    )

    cl.user_session.set("sql_chat", sql_chat)
    cl.user_session.set("answer_chat", answer_chat)


@cl.on_message
async def main(msg: cl.Message):
    sql_chat = cl.user_session.get("sql_chat")
    answer_chat = cl.user_session.get("answer_chat")
    database = cl.user_session.get("database")

    if not sql_chat or not answer_chat or not database:
        await cl.Message(
            "Session is not initialized. Please refresh or check your Gemini API key configuration."
        ).send()
        return

    user_input = (msg.content or "").strip()
    if not user_input:
        await cl.Message("Please enter a question about the sales dataset.").send()
        return

    fixed_sql_prompt = gemini_utils.create_table_definition_prompt(df, "Sales")
    final_prompt = gemini_utils.combine_prompts(fixed_sql_prompt, user_input)

    try:
        logging.info("Generating SQL with Gemini (%s)...", gemini_utils.DEFAULT_MODEL)
        response = gemini_utils.generate_sql(sql_chat, final_prompt)
        proposed_query = db_utils.handle_response(response)
        logging.info("Validated SQL query: %s", proposed_query)
    except ValueError as exc:
        logging.warning("Rejected generated SQL: %s", exc)
        await cl.Message(
            f"Could not generate a safe read-only SELECT query for that request: {exc}"
        ).send()
        return
    except Exception as exc:
        logging.exception("Error generating SQL query")
        await cl.Message(f"Error generating SQL query: {exc}").send()
        return

    try:
        result = db_utils.execute_query(database, proposed_query)
    except Exception as exc:
        logging.exception("Error executing SQL query: %s", proposed_query)
        await cl.Message(
            f"The generated SQL query failed to execute.\n\n**Query:**\n```sql\n{proposed_query}\n```\n\n**Error:** {exc}"
        ).send()
        return

    try:
        final_response = gemini_utils.final_answer(answer_chat, user_input, result)
    except Exception as exc:
        logging.exception("Error formatting final answer")
        await cl.Message(
            f"Query executed, but failed to format the response: {exc}\n\n**Raw Result:** `{result}`"
        ).send()
        return

    await cl.Message(final_response).send()
