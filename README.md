# Text2SQL

Ask plain-English questions about tabular sales data and get conversational answers powered by Google Gemini and SQLite.

## What It Does

Text2SQL turns natural-language questions into read-only SQLite `SELECT` queries, executes them against an in-memory database, and formats the results into a concise response or Markdown table inside a Chainlit chat UI.

It ships with a sample sales dataset ([`data/sales_data_sample.csv`](data/sales_data_sample.csv)) containing **17 columns** and **2,823 rows**, loaded into a table named `Sales`.

## Stack

- **Google Gemini (`gemini-3.8-flash`)** via the `google-genai` SDK for SQL generation and result formatting.
- **Chainlit** for the authenticated chat interface.
- **SQLAlchemy + SQLite** (`PRAGMA query_only = ON` and strict `SELECT` validation) for safe, read-only query execution.
- **Pandas** for loading the CSV dataset.

## Project Structure

- `main.py`: Chainlit entry point, environment-backed password authentication, per-session chat setup, and error handling.
- `gemini_utils.py`: `google-genai` client/chat helpers, schema prompt builder, and response formatter.
- `db_utils.py`: Read-only SQLite setup, Markdown code-fence stripping, `SELECT`-only validation, and query execution.
- `data/sales_data_sample.csv`: Sample sales dataset (17 columns, 2,823 rows).

## Getting Started

1. **Clone the repository and install dependencies**

   ```bash
   git clone https://github.com/Aayush4396/Text2SQL.git
   cd Text2SQL
   pip install -r requirements.txt
   ```

2. **Configure environment variables**

   Copy `.env.example` to `.env` and fill in your values:

   ```env
   GEMINI_API_KEY=your-gemini-api-key-here
   APP_USERNAME=your-login-username
   APP_PASSWORD=your-strong-password
   CHAINLIT_AUTH_SECRET=your-chainlit-auth-secret
   ```

   - Generate a `CHAINLIT_AUTH_SECRET` with `chainlit create-secret`.
   - `API_KEY` is also accepted as a fallback for `GEMINI_API_KEY`.
   - You can optionally set `GEMINI_MODEL` to override the default `gemini-3.8-flash`.

3. **Run the app**

   ```bash
   chainlit run main.py
   ```

   Open the URL printed by Chainlit (by default `http://localhost:8000`) and sign in with `APP_USERNAME` and `APP_PASSWORD`.

## Repo

[github.com/Aayush4396/Text2SQL](https://github.com/Aayush4396/Text2SQL)
