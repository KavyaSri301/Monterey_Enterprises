from pathlib import Path
from dotenv import load_dotenv
from urllib.parse import quote_plus
import os, json
import time
import pandas as pd
import streamlit as st
from openai import AzureOpenAI  
from sqlalchemy import create_engine
from azure.core.credentials import AzureKeyCredential
from azure.search.documents import SearchClient
from fuzzywuzzy import fuzz
from prompts import nl_to_sql_prompt,analysis_prompt
from log_to_blob import log_query_to_blob
from predictions import predict_load, predict_coe


load_dotenv()

st.set_page_config(
    page_title="Monterey Enterprises AI Energy Assistant",
    layout="wide",
    page_icon="🤖",
)

client = AzureOpenAI(
    api_key        = os.getenv("OPENAI_API_KEY"),
    azure_endpoint = os.getenv("OPENAI_API_BASE"),       
    api_version    = os.getenv("OPENAI_API_VERSION")    
)
DEPLOYMENT_NAME = os.getenv("OPENAI_DEPLOYMENT_NAME")

server   = os.getenv("AZURE_SQL_SERVER")
database = os.getenv("AZURE_SQL_DATABASE")
username = os.getenv("AZURE_SQL_USERNAME")
password = os.getenv("AZURE_SQL_PASSWORD")
driver   = "ODBC Driver 18 for SQL Server"

AZURE_SEARCH_ENDPOINT = os.getenv("AZURE_SEARCH_ENDPOINT")
AZURE_SEARCH_KEY = os.getenv("AZURE_SEARCH_KEY")        
AZURE_SEARCH_INDEX_1 = os.getenv("AZURE_SEARCH_INDEX_1")          
AZURE_SEARCH_INDEX_2 = os.getenv("AZURE_SEARCH_INDEX_2")  

def azure_search_query(query: str, top_k, index=None):
    """Searches Azure Cognitive Search for relevant documents."""
    search_client = SearchClient(
        endpoint=AZURE_SEARCH_ENDPOINT,  
        index_name=AZURE_SEARCH_INDEX_1,                
        credential=AzureKeyCredential(AZURE_SEARCH_KEY)  
    )

    results = search_client.search(query, top=top_k)
    
    return [doc for doc in results]


def nl_to_sql(question: str) -> str:
    """This function converts a natural language question into an SQL query by augmenting it with relevant schema and examples from Azure search results."""
    question1=question
    question1+=".Retrieve the entire schema and examples related to this"
    print(question1)
    results = azure_search_query(query=question1, top_k=25, index=AZURE_SEARCH_INDEX_1)
    relevant_schema = []
    relevant_examples = []
    system_prompt=nl_to_sql_prompt()
    for doc in results:
        title = doc.get("title", "").lower()
        chunk = doc.get("chunk", "").strip()

        if "schema" in title:
            relevant_schema.append(chunk)
        elif "example" in title or "examples" in title:
            relevant_examples.append(chunk)


    schema_text = "\n\n".join(relevant_schema) if relevant_schema else "No schema found."
    examples_text = "\n\n".join(relevant_examples) if relevant_examples else "No examples found."
    augmented_system_prompt = f"""
###query
{question}

{system_prompt}

### Relevant Examples:
{examples_text}

### Relevant Schema:
{schema_text}
"""

    response = client.chat.completions.create(
        model=DEPLOYMENT_NAME,
        messages=[
            {"role": "system", "content": augmented_system_prompt},
            {"role": "user", "content": question},
        ],
        temperature=0.1,
        max_tokens=15000,
    )
    sql = response.choices[0].message.content.strip()

    return sql



def analysis(question: str, df: pd.DataFrame = None, search_text: str = "") -> str:
    """This function generates insights based on a user query, utilizing optional data from a DataFrame and search context, and returns the analysis result."""
    prompt=analysis_prompt()
    messages = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": f"Question: {question}"}
    ]
    
    if df is not None and not df.empty:
        df_str = df.to_string(index=False)  
        messages.append({
            "role": "user",
            "content": f"Here are the inputs from SQL:\n```text\n{df_str}\n```"
        })
    else:
        messages.append({
            "role": "user",
            "content": "There was no data returned from the SQL query, but please generate insights based on the question."
        })
    if search_text:
        messages.append({
            "role": "user",
            "content": f"Here is some relevant context from search results:\n```text\n{search_text}\n```"
        })

    response = client.chat.completions.create(
        model=DEPLOYMENT_NAME,
        messages=messages,
        temperature=0.1,
        max_tokens=8000,
    )
    answer = response.choices[0].message.content.strip()
    return answer


@st.cache_resource(show_spinner=False)
def get_engine():
    """This function creates and returns an SQLAlchemy engine for connecting to a SQL Server database using provided connection details."""
    conn_uri = (
        f"mssql+pyodbc://{quote_plus(username)}:{quote_plus(password)}"
        f"@{server}:1433/{database}"
        f"?driver={quote_plus(driver)}"
    )
    return create_engine(conn_uri, pool_pre_ping=True, fast_executemany=True)


def rerun_sql(query:str):
    """This function executes the SQL query generated from a natural language question and returns the result as a DataFrame."""
    print(query)
    sql=nl_to_sql(query)
    try:
        return pd.read_sql_query(sql, get_engine())
    except Exception as e:
        return e


def run_sql(sql: str, retries: int = 1, question: str = "") -> pd.DataFrame:
    """This function attempts to execute a SQL query, retrying once in case of failure, and reruns with additional context on error."""
    try:
        return pd.read_sql_query(sql, get_engine())
    except Exception as e:
        if(retries==1):
            return run_sql(sql,0,question)
        else:
            print("rerunning the sql query")
            question+=e
            return rerun_sql(question)


def classify_response(text: str, question: str) -> str:
    """Return 'sql', 'fallback', 'explore', or 'predict'."""
    stripped = text.lstrip().lower()

    if stripped.startswith("i'm sorry"):
        return "fallback"
    
    if stripped.startswith("to explore this,"):
        return "explore"
    
    first_token = stripped.split(None, 1)[0] if stripped else ""
    if first_token in {"declare", "with", "select", "use"}:
            if fuzz.partial_ratio(question.lower(), "predict the day ahead coe") > 95 or fuzz.partial_ratio(question.lower(), "predict the day ahead load") >=95 or "predict coe" in question.lower() or "predict the load" in question.lower() or "predict the dayahead coe" in question.lower():
                return "predict"
            return "sql"
    
    return "fallback"  


st.sidebar.markdown("🚀 **Quick Start**", unsafe_allow_html=True)

quick_questions = [
    "Predict the load for May 23rd",
    "Predict COE for May 7th",
    "How are outages and load related?",
    "When did we see the similar scenario similar to the May 30th? ",
    "Rank the top three drivers of LMP spikes for May 1st week. ",
    "Give me a breakdown of how forecasted load, weather, fuel usage, and outages influenced the published COE on 9/5/2025."

]

selected_question = None
for q in quick_questions:
    if st.sidebar.button(f"💡 {q}"):
        selected_question = q
        st.session_state["quick_query"] = q


st.markdown("""
    <style>
    /* Quick Start Buttons */
    div[data-testid="stSidebar"] div[data-testid="stButton"] button {
        display: block;
        width: 100%;
        text-align: left;
        background-color: #ffffff;
        border: 1px solid #e5e7eb;
        border-radius: 10px;
        padding: 0.75rem 1rem;
        margin-bottom: 0.6rem;
        color: #1f2937;
        font-size: 15.2px;
        font-weight: 500;
        font-family: 'Segoe UI', sans-serif;
        box-shadow: 0 1px 2px rgba(0,0,0,0.04);
        transition: all 0.2s ease;
    }

    div[data-testid="stSidebar"] div[data-testid="stButton"] button:hover {
        background-color: #f9fafb;
        border-color: #d1d5db;
        box-shadow: 0 2px 4px rgba(0,0,0,0.06);
    }

    /* Fix emoji alignment inside the button */
    div[data-testid="stSidebar"] div[data-testid="stButton"] button > div {
        display: flex;
        align-items: center;
        gap: 0.5rem;
    }
    </style>
""", unsafe_allow_html=True)


st.markdown("""
    <div style="text-align:center; padding:1.4rem;
                background:linear-gradient(90deg,#7e3af2 0%,#6c2bd9 100%);
                border-radius:12px; margin-bottom:2.2rem;">
        <h1 style="color:#fff;margin:0;">🤖 Monterey Enterprises AI Energy Assistant</h1>
        <p style="color:#fff;font-size:1.05rem;">
            Ask natural questions about load, prices, outages, and forecasts – powered by AI
        </p>
    </div>
""", unsafe_allow_html=True)


start_time = time.time()
with st.form("query_form"):
    query = st.text_input("**Enter your query:**", value=st.session_state.get("quick_query", ""))
    run = st.form_submit_button("▶️ Run Query")
 
    if run:
        if not query.strip():
            st.warning("Please enter a question.")
            st.stop()
        if "quick_query" in st.session_state:
            del st.session_state["quick_query"]
 
        with st.spinner("Generating response …"):
            try:
                response_txt = nl_to_sql(query.strip())
            except Exception as e:
                st.error(f"❌ Generation failed: {e}")
                st.stop()
 
        category = classify_response(response_txt,query)
        ans = None

        if category == "fallback":
            st.warning(response_txt)
            st.stop()
 
        elif category == "sql":
            sql = response_txt
 
            tabs = st.tabs(["🧾 SQL Query", "📊 Output Table", "🧠 Insights"])
 
            with tabs[0]:
                st.code(sql, language="sql")
                st.success("SQL query generated.")
 
            with tabs[1]:
                table_placeholder = st.empty()
                table_placeholder.info("⏳ Running query against Azure SQL …")
 
            with tabs[2]:
                insight_placeholder = st.empty()
                insight_placeholder.info("⏳ Generating insights …")
 
            with st.spinner("Running query against Azure SQL …"):
                try:
                    df = run_sql(sql,1,query)
 
                    if not df.empty:
                        row = df.iloc[0].to_dict()
 
                        inputs = {
                            key: float(value) if isinstance(value, (int, float)) else str(value)
                            for key, value in row.items()
                            if value is not None
                        }
                        ans = analysis(query.strip(), df,"")
 
                        with tabs[1]:
                            table_placeholder.empty()  
                            st.dataframe(df, use_container_width=True)
 
                        with tabs[2]:
                            insight_placeholder.empty()
                            st.markdown("AI‑Generated Insights")
                            st.write(ans)
 
                    else:
                        with tabs[1]:
                            table_placeholder.warning("⚠️ No data returned from SQL.")
                        ans = analysis(query.strip(), None,"")
                        with tabs[2]:
                            insight_placeholder.empty()
                            st.markdown("AI‑Generated Insights")
                            st.write(ans)
 
                except Exception as e:
                    print(e)
                    end=time.time()
                    t_t=end-start_time
                    try:
                        log_query_to_blob(
                            query=query.strip(),total_time=t_t,
                            sql_query=sql if 'sql' in locals() else None,
                            insights=e
                        )
                    except Exception as e:
                        st.error(f"❌ Logging to blob failed: {e}")


                    st.error("It seems there was an issue with the connection or the generation process. Please try again later or re-enter your query.")
                    st.stop()
        

        elif category == "predict":
            sql = response_txt
            print("predict")
            tabs = st.tabs(["🧾 SQL Query", "📊 Output Table", "🧠 Insights"])

            with tabs[0]:
                st.code(sql, language="sql")
                st.success("SQL query generated.")

            with tabs[1]:
                table_placeholder = st.empty()
                table_placeholder.info("⏳ Running query against Azure SQL …")

            with tabs[2]:
                insight_placeholder = st.empty()
                insight_placeholder.info("⏳ Generating insights …")

            with st.spinner("Running query against Azure SQL …"):
                try:
                    df = run_sql(sql,1,query)
                    load=""
                    coe=""
                    if not df.empty:
                        row = df.iloc[0].to_dict()
                        len=len(df)
                        print(row)
                        for index, row in df.iterrows():
                            row_dict = row.to_dict()  
                            print(row_dict) 
                            inputs = {
                                "hour_ept": row.get("end_hour_ept", ""),
                                "total_mw": float(row.get("total_mw", 0)),
                                "forecast_load_mw": float(row.get("forecast_load_mw", 0)),
                                "avg_temperature_f": float(row.get("avg_temperature_f", 0)),
                                "avg_real_feel": float(row.get("avg_real_feel", 0)),
                                "avg_wind_speed": float(row.get("avg_wind_speed", 0)),
                                "avg_chance_precip": float(row.get("avg_chance_precip", 0)),
                                "avg_cloud_cover": float(row.get("avg_cloud_cover", 0)),
                                "total_outages_mw": float(row.get("total_outages_mw", 0)),
                                "avg_coe_mw": float(row.get("avg_coe_mw", 0)),
                                "solar_forecast": float(row.get("solar_forecast", 0)),
                                "wind_forecast": float(row.get("wind_forecast", 0))
                            }
                            inputs['hour_ept'] = inputs['hour_ept'].strftime('%Y-%m-%d')
                            load += predict_load(inputs)
                            coe += predict_coe(inputs)
                        content = f"Predicted loads is {load} MW and predicted COEs is {coe} MW."
                        ans = analysis(query.strip(), df, content)
                        with tabs[1]:
                            table_placeholder.empty()  
                            st.dataframe(df, use_container_width=True)

                        with tabs[2]:
                            insight_placeholder.empty()
                            st.markdown("AI‑Generated Insights")
                            st.write(ans)

                    else:
                        with tabs[1]:
                            table_placeholder.warning("⚠️ No data returned from SQL.")
                        ans = analysis(query.strip(), None, "")
                        with tabs[2]:
                            insight_placeholder.empty()
                            st.markdown("AI‑Generated Insights")
                            st.write(ans)

                except Exception as e:
                    print(e)
                    end=time.time()
                    t_t=end-start_time
                    try:
                        log_query_to_blob(
                            query=query.strip(),total_time=t_t,
                            sql_query=sql if 'sql' in locals() else None,
                            insights=e
                        )
                    except Exception as e:
                        st.error(f"❌ Logging to blob failed: {e}")

                    st.error("It seems there was an issue with the connection or the generation process. Please try again later or re-enter your query.")
                    st.stop()

             
        else:
            with st.spinner("Generating Insights …"):
                search_results = azure_search_query(query=query.strip(), top_k=5, index=AZURE_SEARCH_INDEX_2)
                if search_results:
                    search_text = "\n\n".join([doc.get("chunk", "") for doc in search_results])
                    ans = analysis(query.strip(), None,search_text)  
                else:
                    ans = analysis(query.strip())
                
                st.info(f"**Insights**: {ans}")
        end_time = time.time()
        total_time = end_time - start_time
        print("Total time taken",total_time)
        try:
            log_query_to_blob(
                query=query.strip(),total_time=total_time,
                sql_query=sql if 'sql' in locals() else None,
                insights=ans
            )
        except Exception as e:
            st.error(f"❌ Logging to blob failed: {e}")
