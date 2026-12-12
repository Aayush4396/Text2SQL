import os
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()

DEFAULT_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")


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


def create_chat(client, system_instruction=None, temperature=0.0):
    """Create a fresh per-session Gemini chat instance."""
    config = types.GenerateContentConfig(
        system_instruction=system_instruction,
        temperature=temperature,
    )
    return client.chats.create(model=DEFAULT_MODEL, config=config)


def create_table_definition_prompt(df, table_name):
    """Create a SQLite schema prompt from a DataFrame's columns.

    Args:
        df (pd.DataFrame): DataFrame whose columns define the table.
        table_name (str): Name of the table within the database.

    Returns:
        str: Schema description prompt.
    """
    columns = ",".join(str(x) for x in df.columns)
    return (
        "### sqlite table, with its properties:\n"
        "#\n"
        f"# {table_name}({columns})\n"
        "#\n"
    )


def combine_prompts(fixed_sql_prompt, user_query):
    """Combine the fixed table schema prompt with the user's question."""
    final_user_input = (
        f"### A query to answer: {user_query}.\n"
        "Return only a single SQLite SELECT query starting with 'SELECT'.\n"
        "Do not wrap the SQL in Markdown code fences or include any explanation."
    )
    return fixed_sql_prompt + final_user_input


def generate_sql(chat, prompt):
    """Send a SQL generation prompt to the session's Gemini chat."""
    return chat.send_message(prompt)


def final_answer(chat, query, answer):
    """Format SQL query results into a conversational answer using the session chat."""
    prompt = (
        "Given the following question and SQL query result, formulate a clear answer in simple language:\n\n"
        f"Question: {query}\n\n"
        f"Result: {answer}\n\n"
        "Note: If the result is empty, state clearly that no matching records were found. "
        "If the question can be answered in one line, keep it concise; otherwise present multi-column data as a Markdown table. "
        "Format monetary values in dollars and combine customer first and last names where appropriate."
    )
    response = chat.send_message(prompt)
    return (response.text or "").strip() or "No response generated."
