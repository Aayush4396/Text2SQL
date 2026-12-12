# Text2SQL

Ask plain-English questions about tabular data and get streamed answers, interactive tables, and Plotly charts powered by Google Gemini and read-only SQLite.

## What It Does

Text2SQL turns natural-language questions into validated, read-only SQLite `SELECT` queries, self-corrects SQL errors automatically, renders results as interactive tables and charts, and streams a concise summary inside a Chainlit chat UI.

It ships with a sample sales dataset ([`data/sales_data_sample.csv`](data/sales_data_sample.csv)) containing **17 columns** and **2,823 rows**, loaded into a table named `Sales` — and you can attach any `.csv` file in chat to query your own data for that session.

## Modernized Architecture

- **Google Gemini (`gemini-3.8-flash`)** via the async `google-genai` SDK (`client.aio.chats`) with **Pydantic structured outputs** (`SQLGenerationResponse`) and **token streaming**.
- **Rich Schema & Date Normalization:** Automatically normalizes date-like columns (such as `ORDERDATE`) to ISO `YYYY-MM-DD`, infers SQLite column types, and includes sample rows and distinct categorical values in the schema prompt.
- **SQL Self-Correction:** Automatically retries up to 2 times if SQLite returns a syntax or column error, feeding the error back to Gemini.
- **Defense-in-Depth Read-Only SQL:** Enforces single-statement `SELECT` validation, `PRAGMA query_only = ON`, and SQLite's C-level `set_authorizer` callback.
- **Chainlit 2.x UI:** Expandable `cl.Step` showing the generated SQL and row count, interactive `cl.Dataframe` tables, automatic `cl.Plotly` bar/line/pie charts, and per-session CSV uploads.

## Project Structure

- `main.py`: Chainlit app, env-backed login, per-session async chats, CSV upload handling, `cl.Step` / `cl.Dataframe` / `cl.Plotly` rendering, and streaming.
- `gemini_utils.py`: `google-genai` async client/chat helpers, rich schema prompt builder, structured SQL plan + retry loop, and streaming formatter.
- `db_utils.py`: Date normalization, read-only SQLite engine (`PRAGMA query_only = ON` + `set_authorizer`), Markdown fence stripping, and `SELECT`-only validation.
- `tests/test_text2sql.py`: Unit tests for SQL validation, authorizer enforcement, date normalization, schema prompt generation, and JSON parsing.
- `data/sales_data_sample.csv`: Sample sales dataset (17 columns, 2,823 rows).
- `Dockerfile`: Container configuration for local Docker or Cloud Run deployment.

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
   - Set `GEMINI_MODEL` to override the default `gemini-3.8-flash`.

3. **Run locally**

   ```bash
   chainlit run main.py
   ```

   Open `http://localhost:8000` and sign in with `APP_USERNAME` and `APP_PASSWORD`.

4. **Run with Docker**

   ```bash
   docker build -t text2sql .
   docker run -p 8080:8080 --env-file .env text2sql
   ```

5. **Run unit tests**

   ```bash
   python -m unittest discover -s tests
   ```

## Repo

[github.com/Aayush4396/Text2SQL](https://github.com/Aayush4396/Text2SQL)
