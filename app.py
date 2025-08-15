#!/usr/bin/env python3
"""
Appointments Analytics Dashboard
Complete production-ready application with AI integration and robust fallback system
"""

import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import re
import time
import threading
import queue
from datetime import datetime
from sqlalchemy import create_engine, text, inspect
import subprocess
from openai import OpenAI
import os

# Initialize OpenAI client
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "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")
client = OpenAI(api_key=OPENAI_API_KEY)

# Try to import ollama - make it optional
try:
    import ollama
    OLLAMA_AVAILABLE = True
except ImportError:
    OLLAMA_AVAILABLE = False
    st.warning("⚠️ Ollama not installed. AI features will be disabled. Install with: pip install ollama")

# --- DATABASE CONFIGURATION ---
# config = {
#     'db_type': 'mysql',
#     'host': 'localhost',
#     'port': 8889,
#     'database': 'demo_appointments',
#     'username': 'root',
#     'password': 'root'
# }
config = {
    'db_type': 'mysql',
    'host': os.getenv('DB_HOST', 'mysql'),
    'port': int(os.getenv('DB_PORT', '3306')),
    'database': os.getenv('DB_NAME', 'demo_appointments'),
    'username': os.getenv('DB_USER', 'app'),
    'password': os.getenv('DB_PASSWORD', 'app_pw'),
}

def get_engine():
    """Create database engine"""
    db_url = f"mysql+pymysql://{config['username']}:{config['password']}@{config['host']}:{config['port']}/{config['database']}"
    return create_engine(db_url)

# @st.cache_data
def get_table_names():
    """Get all table names from database"""
    engine = get_engine()
    inspector = inspect(engine)
    return inspector.get_table_names()

def match_schema_open(question: str, all_tables: list, engine):
    """Match tables and get schema based on question"""
    matched_tables = []
    table_columns = {}
    common_columns = set()
    inspector = inspect(engine)
    years = re.findall(r"20\d{2}", question)
    locations = ["vega", "janest", "kingst", "officest", "workst", "laurent"]

    for table in all_tables:
        if not table.startswith("appointments_"):
            continue
        if years and any(year in table for year in years):
            matched_tables.append(table)
        elif any(loc in table.lower() for loc in locations):
            matched_tables.append(table)

    if not matched_tables:
        matched_tables = [t for t in all_tables if t.startswith("appointments_")]

    schema = ""
    for table in matched_tables:
        schema += f"\nTable: {table}\n"
        columns = []
        try:
            columns = [col['name'] for col in inspector.get_columns(table)]
            table_columns[table] = columns
            schema += "\n".join(f" - {c}" for c in columns) + "\n"
        except:
            continue

    if matched_tables and table_columns:
        common_columns = set(table_columns[matched_tables[0]])
        for cols in table_columns.values():
            common_columns.intersection_update(cols)
    else:
        common_columns = set()

    return matched_tables, schema, table_columns, list(common_columns)

def execute_query_safely(sql, timeout=30):
    """Execute SQL with strict timeout"""
    try:
        engine = get_engine()
        with engine.connect() as conn:
            conn.execute(text(f"SET SESSION max_execution_time = {timeout * 1000}"))
            result = conn.execute(text(sql))
            df = pd.DataFrame(result.fetchall(), columns=result.keys())
            return df, None
    except Exception as e:
        return None, str(e)

# --- AI SERVICE FUNCTIONS ---
def check_ollama_service():
    """Check if Ollama service is running and model is available"""
    if not OLLAMA_AVAILABLE:
        return {
            'service_running': False,
            'models_available': [],
            'target_model_available': False,
            'status': 'not_installed',
            'error': 'Ollama package not installed'
        }
    
    try:
        # Test if Ollama is accessible
        models = ollama.list()
        models_list = models.get('models', [])
        if models_list:  # make sure list is not empty
            model_name = models_list[0].model
            
        # available_models = [model in models_list]
        available_models = [m.model for m in models_list]
        # st.warning(available_models)  # deepseek-coder:33b

        # Check for available models in order of preference
        preferred_models = [ "deepseek-coder:1.3b","deepseek-coder:6.7b", "wizardcoder:33b","deepseek-coder:33b", "codellama:13b", "codellama:7b", "mistral:7b"]
        best_model = None
        
        for model in preferred_models:
            if model in available_models:
                best_model = model
                st.warning('Best Local Model - '+ best_model)
                break
        
        return {
            'service_running': True,
            'models_available': available_models,
            'target_model_available': best_model is not None,
            'best_model': best_model,
            'status': 'healthy' if best_model else 'no_models'
        }
    except Exception as e:
        return {
            'service_running': False,
            'models_available': [],
            'target_model_available': False,
            'status': 'service_down',
            'error': str(e)
        }

def run_query(sql):
    try:
        engine = get_engine()
        with engine.connect() as conn:
            result = conn.execute(text(sql))
            df = pd.DataFrame(result.fetchall(), columns=result.keys())
            return df
    except Exception as e:
        return str(e)

def query_openai_with_robust_timeout(prompt, timeout=45):
    """Enhanced LLM query with OpenAI instead of Ollama"""
    result_queue = queue.Queue()

    def llm_worker():
        try:
            response = client.chat.completions.create(
                model="gpt-4o",  # Or another GPT model you prefer
                messages=[
                    {"role": "system", "content": "You are a helpful SQL expert."},
                    {"role": "user", "content": prompt}
                ],
                temperature=0.1,
                max_tokens=1200
            )
            result_text = response.choices[0].message.content
            result_queue.put(('success', result_text))
        except Exception as e:
            result_queue.put(('error', f"OpenAI API Error: {str(e)}"))

    worker_thread = threading.Thread(target=llm_worker)
    worker_thread.daemon = True
    worker_thread.start()
    worker_thread.join(timeout)

    if worker_thread.is_alive():
        return None, "Timeout: LLM took too long to respond"

    if not result_queue.empty():
        status, result = result_queue.get()
        if status == 'success':
            return result, None
        else:
            return None, result

    return None, "No response from OpenAI API"
    
def query_llama_with_robust_timeout(prompt, timeout=45000):
    """Enhanced LLM query with better error handling"""
    if not OLLAMA_AVAILABLE:
        return None, "Ollama not available"
        
    result_queue = queue.Queue()
    
    def llm_worker():
        try:
            # Check service status
            service_status = check_ollama_service()
            if not service_status['service_running']:
                result_queue.put(('error', f"Ollama service not running: {service_status.get('error', 'Unknown error')}"))
                return
            
            if not service_status['target_model_available']:
                result_queue.put(('error', f"No suitable models available. Available: {service_status['models_available']}"))
                return
            
            model = service_status['best_model']
            # model ="deepseek-coder:33b"
            # Make the API call
            response = ollama.chat(
                model=model,
                messages=[{'role': 'user', 'content': prompt}],
                options={
                    'temperature': 0.1,
                    'num_predict': 1200,
                    'num_ctx': 4096,
                }
            )
            result_queue.put(('success', response['message']['content']))
            
        except Exception as e:
            result_queue.put(('error', f"LLM Error: {str(e)}"))
    
    # Start worker thread
    worker_thread = threading.Thread(target=llm_worker)
    worker_thread.daemon = True
    worker_thread.start()
    worker_thread.join(timeout)
    
    # Check results
    if worker_thread.is_alive():
        return None, "Timeout: LLM took too long to respond"
    
    if not result_queue.empty():
        status, result = result_queue.get()
        if status == 'success':
            return result, None
        else:
            return None, result
    
    return None, "No response from LLM"

# --- SQL GENERATION FUNCTIONS ---
def generate_ai_prompt(question, matched_tables, common_cols):
    st.warning('Using Open AI ' )
    """Generate optimized prompt for AI"""
    # Build the UNION ALL structure
    union_selects = []
    for table in matched_tables:
        union_selects.append(f"SELECT {', '.join(common_cols)} FROM {table}")
    union_structure = " UNION ALL ".join(union_selects)
    
    prompt = f"""
You are a MySQL expert. Generate EXACTLY 4 SQL queries for: "{question}"

AVAILABLE TABLES: {', '.join(matched_tables)}
AVAILABLE COLUMNS: {', '.join(common_cols)}

CRITICAL RULES:
1. ONLY use tables: {', '.join(matched_tables)}
2. ONLY use common columns: {', '.join(common_cols)}
- Each query must be complete and valid MySQL
- Use the exact format with ### headers
- No explanations, only SQL queries
3. If multiple tables, ALWAYS use UNION ALL with identical column structure. ONLY use common columns: {', '.join(common_cols)}
4. All non-aggregated columns MUST be in GROUP BY
5. Use DATE_FORMAT(timeIn, '%Y-%m') for month filtering
6. Handle NULLs: IFNULL(column, 'Unknown')
7. Add LIMIT clauses for performance
8. NO markdown, NO explanations - SQL only
9. If the query requires selecting non-aggregated fields, and you know they are functionally dependent on the grouped fields, you can wrap them in aggregates like MAX() or MIN() to comply with the mode.
10. When generating SQL queries that use UNION or UNION ALL, ensure that all SELECT statements have:
	•	The same number of columns,
	•	The same column order, and
	•	Compatible data types for each corresponding column position.




1. ONLY use tables: {', '.join(matched_tables)} when using UNION ALL
2. ONLY use common columns: {', '.join(common_cols)} when using UNION ALL
## REQUIRED OUTPUT FORMAT FOR RESULTS:

### Total Count ###
[SQL for total appointments - simple COUNT(*)]

### Time Trend ###  
[SQL for time-based analysis with proper DATE_FORMAT grouping]

### Category Breakdown ###
[SQL for categorical analysis with proper grouping]

### Top Performers ###
[SQL for ranking/top items with proper aggregation]

**REMEMBER:** Every non-aggregated column in SELECT must appear in GROUP BY clause!

Generate these 4 queries with the ### titles exactly as shown above.
"""
    return prompt


# --- SQL GENERATION FUNCTIONS ---
def generate_openai_prompt(question, matched_tables, common_cols):
    """Generate optimized prompt for AI"""
    # Build the UNION ALL structure
    union_selects = []
    
    prompt = f"""
You are a MySQL expert. Generate EXACTLY 4 SQL queries for: "{question}"


CRITICAL RULES:
1. ONLY use tables: {', '.join(matched_tables)}
2. ONLY use common columns: {', '.join(common_cols)}
- Each query must be complete and valid MySQL

1. ONLY use tables: {', '.join(matched_tables)} when using UNION ALL
2. ONLY use common columns: {', '.join(common_cols)} when using UNION ALL
## REQUIRED OUTPUT FORMAT FOR RESULTS:

### Total Count ###
[SQL for total appointments - simple COUNT(*)]

**REMEMBER:** Every non-aggregated column in SELECT must appear in GROUP BY clause!

Generate these 4 queries with the ### titles exactly as shown above.
"""
    return prompt

# ### Total Count ###
# SELECT COUNT(*) as total_appointments
# FROM (
# {union_structure}
# ) AS merged;

# ### Time Trend ###
# SELECT 
#     DATE_FORMAT(timeIn, '%Y-%m') as month,
#     MONTHNAME(timeIn) as month_name,
#     COUNT(*) as appointments
# FROM (
# {union_structure}
# ) AS merged
# WHERE timeIn IS NOT NULL
# GROUP BY DATE_FORMAT(timeIn, '%Y-%m'), MONTHNAME(timeIn)
# ORDER BY month
# LIMIT 12;

# ### Branch Analysis ###
# SELECT 
#     IFNULL(branch, 'Unknown') as branch,
#     COUNT(*) as appointments
# FROM (
# {union_structure}
# ) AS merged
# GROUP BY branch
# ORDER BY appointments DESC
# LIMIT 10;

# ### Sales Performance ###
# SELECT 
#     IFNULL(salesRep, 'Unknown') as sales_rep,
#     IFNULL(branch, 'Unknown') as location,
#     COUNT(*) as appointment_count
# FROM (
# {union_structure}
# ) AS merged
# WHERE salesRep IS NOT NULL
# GROUP BY salesRep, branch
# ORDER BY appointment_count DESC
# LIMIT 15;
def extract_sql_improved(text):
    """Enhanced SQL extraction with better cleaning"""
    if not text or not text.strip():
        return ""
    
    text = text.strip()
    
    # Remove markdown code blocks
    if "```" in text:
        code_blocks = re.findall(r"```(?:sql)?\s*(.*?)```", text, re.IGNORECASE | re.DOTALL)
        for block in code_blocks:
            block = block.strip()
            if any(keyword in block.upper() for keyword in ['SELECT', 'WITH', 'INSERT', 'UPDATE', 'DELETE']):
                return clean_sql(block)
    
    # Handle direct SQL (no code blocks)
    sql_match = re.search(r'((?:SELECT|WITH|INSERT|UPDATE|DELETE).*?)(?=\n\s*(?:SELECT|WITH|INSERT|UPDATE|DELETE)|$)', 
                         text, re.IGNORECASE | re.DOTALL)
    
    if sql_match:
        return clean_sql(sql_match.group(1))
    
    # Fallback: if it contains SQL keywords, try to clean it
    if any(keyword in text.upper() for keyword in ['SELECT', 'FROM', 'WHERE']):
        return clean_sql(text)
    
    return ""

def clean_sql(sql_text):
    """Clean and format SQL text"""
    if not sql_text:
        return ""
    
    # Remove excessive whitespace
    sql_text = re.sub(r'\n\s*\n', '\n', sql_text)
    sql_text = re.sub(r'^\s+', '', sql_text, flags=re.MULTILINE)
    sql_text = sql_text.strip()
    
    # Ensure it ends with semicolon
    if sql_text and not sql_text.endswith(';'):
        sql_text += ';'
    
    return sql_text

def parse_ai_response(ai_result):
    """Parse AI response to extract queries"""
    queries = []
    # st.warning(ai_result)
    if not ai_result or not ai_result.strip():
        return queries
    
    try:
        # Split by ### headers
        parts = re.split(r'##\s*([^#\n]+?)\s*##', ai_result, flags=re.IGNORECASE)
        # st.warning(parts)
        # st.warning(len(parts))
        if len(parts) >= 1:
            for i in range(1, len(parts), 2):
                if i + 1 < len(parts):
                    title = parts[i].strip()
                    sql_content = parts[i + 1].strip()
                    sql = extract_sql_improved(sql_content)
                    
                    if sql and 'SELECT' in sql.upper():
                        queries.append((title, sql))
        
        return queries[:4]
        
    except Exception as e:
        st.error(f"Error parsing AI response: {e}")
        return []

def create_intelligent_fallback_queries(question, matched_tables, common_cols):
    """Create smart fallback queries based on question analysis"""
    if not matched_tables or not common_cols:
        return []
    
    # Build UNION structure
    union_selects = []
    for table in matched_tables:
        union_selects.append(f"SELECT {', '.join(common_cols)} FROM {table}")
    union_base = " UNION ALL ".join(union_selects)
    
    queries = []
    question_lower = question.lower()
    
    # Analyze question intent
    wants_time_analysis = any(word in question_lower for word in 
                             ['month', 'time', 'trend', 'when', 'date', 'year', 'seasonal'])
    wants_branch_analysis = any(word in question_lower for word in 
                               ['branch', 'location', 'office', 'where', 'site'])
    wants_sales_analysis = any(word in question_lower for word in 
                              ['sales', 'rep', 'representative', 'who', 'performance', 'top'])
    wants_overview = any(word in question_lower for word in 
                        ['overview', 'dashboard', 'summary', 'total', 'all'])
    
    # 1. Total count query
    queries.append(("Total Count", f"""
SELECT COUNT(*) as total_appointments
FROM (
{union_base}
) AS merged;
""".strip()))
    
    # 2. Time analysis
    if (wants_time_analysis or wants_overview) and 'timeIn' in common_cols:
        queries.append(("Time Trend", f"""
SELECT 
    DATE_FORMAT(timeIn, '%Y-%m') as month,
    YEAR(timeIn) as year,
    MONTHNAME(timeIn) as month_name,
    COUNT(*) as appointments
FROM (
{union_base}
) AS merged
WHERE timeIn IS NOT NULL
GROUP BY DATE_FORMAT(timeIn, '%Y-%m'), YEAR(timeIn), MONTHNAME(timeIn)
ORDER BY DATE_FORMAT(timeIn, '%Y-%m')
LIMIT 24;
""".strip()))
    
    # 3. Branch analysis
    if (wants_branch_analysis or wants_overview) and 'branch' in common_cols:
        queries.append(("Branch Analysis", f"""
SELECT 
    IFNULL(branch, 'Unknown') as branch,
    COUNT(*) as appointments,
    ROUND(COUNT(*) * 100.0 / (SELECT COUNT(*) FROM ({union_base}) AS total), 2) as percentage
FROM (
{union_base}
) AS merged
GROUP BY branch
ORDER BY appointments DESC
LIMIT 15;
""".strip()))
    
    # 4. Sales performance
    if (wants_sales_analysis or wants_overview) and 'salesRep' in common_cols:
        if 'branch' in common_cols:
            queries.append(("Sales Performance", f"""
SELECT 
    IFNULL(salesRep, 'Unknown') as sales_rep,
    IFNULL(branch, 'Unknown') as location,
    COUNT(*) as appointment_count
FROM (
{union_base}
) AS merged
WHERE salesRep IS NOT NULL
GROUP BY salesRep, branch
ORDER BY appointment_count DESC
LIMIT 20;
""".strip()))
        else:
            queries.append(("Sales Performance", f"""
SELECT 
    IFNULL(salesRep, 'Unknown') as sales_rep,
    COUNT(*) as appointment_count,
    'All Locations' as location
FROM (
{union_base}
) AS merged
WHERE salesRep IS NOT NULL
GROUP BY salesRep
ORDER BY appointment_count DESC
LIMIT 20;
""".strip()))
    
    # Fill remaining slots if needed
    if len(queries) < 4 and 'status' in common_cols:
        queries.append(("Status Breakdown", f"""
SELECT 
    IFNULL(status, 'Unknown') as appointment_status,
    COUNT(*) as count,
    ROUND(COUNT(*) * 100.0 / (SELECT COUNT(*) FROM ({union_base}) AS total), 2) as percentage
FROM (
{union_base}
) AS merged
GROUP BY status
ORDER BY count DESC;
""".strip()))
    
    return queries[:4]

# --- VISUALIZATION FUNCTIONS ---
def create_kpi_metric(title, value, icon="📊", color="blue"):
    """Create styled KPI metric cards"""
    colors = {
        "blue": "linear-gradient(135deg, #667eea 0%, #764ba2 100%)",
        "green": "linear-gradient(135deg, #56ab2f 0%, #a8e6cf 100%)", 
        "orange": "linear-gradient(135deg, #f093fb 0%, #f5576c 100%)",
        "purple": "linear-gradient(135deg, #4facfe 0%, #00f2fe 100%)"
    }
    
    return f"""
    <div style="
        background: {colors.get(color, colors['blue'])};
        padding: 1.5rem;
        border-radius: 15px;
        color: white;
        text-align: center;
        margin: 0.5rem 0;
        box-shadow: 0 8px 16px rgba(0, 0, 0, 0.1);
    ">
        <div style="font-size: 2.5rem; margin-bottom: 0.5rem;">{icon}</div>
        <div style="font-size: 2.5rem; font-weight: bold; margin: 0.5rem 0;">{value}</div>
        <div style="font-size: 1rem; opacity: 0.9;">{title}</div>
    </div>
    """

def create_advanced_charts(df, title, query_name):
    """Create advanced Plotly charts"""
    if df is None or df.empty:
        return None
    
    try:
        if query_name == "Time Trend":
            fig = go.Figure()
            fig.add_trace(go.Bar(
                x=df['month_name'] if 'month_name' in df.columns else df.iloc[:, 0],
                y=df['appointments'] if 'appointments' in df.columns else df.iloc[:, -1],
                marker_color='#8884d8',
                name='Appointments',
                text=df['appointments'] if 'appointments' in df.columns else df.iloc[:, -1],
                textposition='outside'
            ))
            
            fig.update_layout(
                title=title,
                xaxis_title="Month",
                yaxis_title="Number of Appointments",
                height=400,
                showlegend=False,
                plot_bgcolor='rgba(0,0,0,0)',
                paper_bgcolor='rgba(0,0,0,0)'
            )
            
        elif query_name in ["Branch Analysis", "Branch Performance"]:
            fig = px.bar(df, 
                        x='branch' if 'branch' in df.columns else df.columns[0], 
                        y='appointments' if 'appointments' in df.columns else df.columns[1], 
                        title=title,
                        color='appointments' if 'appointments' in df.columns else df.columns[1],
                        color_continuous_scale='viridis')
            fig.update_layout(height=400)
            
        elif query_name == "Sales Performance":
            fig = go.Figure(data=[go.Table(
                header=dict(
                    values=['Sales Rep', 'Location', 'Appointments'],
                    fill_color='rgba(102, 126, 234, 0.8)',
                    font=dict(color='white', size=14),
                    align="center",
                    height=40
                ),
                cells=dict(
                    values=[
                        df['sales_rep'] if 'sales_rep' in df.columns else df.iloc[:, 0],
                        df['location'] if 'location' in df.columns else df.iloc[:, 1],
                        df['appointment_count'] if 'appointment_count' in df.columns else df.iloc[:, 2]
                    ],
                    fill_color='rgba(240, 240, 240, 0.8)',
                    align="center",
                    font=dict(size=12),
                    height=35
                )
            )])
            fig.update_layout(title=title, height=500)
            
        else:
            # Default chart
            numeric_cols = df.select_dtypes(include=['number']).columns.tolist()
            categorical_cols = df.select_dtypes(exclude=['number']).columns.tolist()
            
            if len(numeric_cols) > 0 and len(categorical_cols) > 0:
                fig = px.bar(df, x=categorical_cols[0], y=numeric_cols[0], 
                           title=title, color=numeric_cols[0],
                           color_continuous_scale='viridis')
                fig.update_layout(height=400)
            else:
                return None
        
        return fig
        
    except Exception as e:
        st.error(f"Chart creation error: {str(e)}")
        return None

def create_summary_text(query_name, df):
    """Generate analytical summaries for each chart"""
    if df is None or df.empty:
        return "**No data available for analysis**"
    
    try:
        if query_name == "Time Trend":
            if 'appointments' in df.columns:
                max_month = df.loc[df['appointments'].idxmax(), 'month_name'] if 'month_name' in df.columns else 'Unknown'
                avg_appointments = df['appointments'].mean()
                return f"""
                **📈 Time Trend Insights:**
                • Peak month: **{max_month}** with **{df['appointments'].max():,}** appointments
                • Monthly average: **{avg_appointments:.0f}** appointments
                • Total months analyzed: **{len(df)}** periods
                • Trend variation: **{((df['appointments'].max() - df['appointments'].min()) / avg_appointments * 100):.0f}%**
                """
        
        elif query_name in ["Branch Analysis", "Branch Performance"]:
            if 'appointments' in df.columns and 'branch' in df.columns:
                top_branch = df.iloc[0]['branch'] if len(df) > 0 else 'Unknown'
                total_branches = len(df)
                return f"""
                **🏢 Branch Performance:**
                • Top performer: **{top_branch}** location
                • Active branches: **{total_branches}** locations
                • Performance distribution analyzed across all markets
                • Data supports strategic planning and resource allocation
                """
        
        elif query_name == "Sales Performance":
            if 'appointment_count' in df.columns:
                top_performer = df.iloc[0]['sales_rep'] if len(df) > 0 and 'sales_rep' in df.columns else 'Unknown'
                avg_performance = df['appointment_count'].mean()
                return f"""
                **👥 Sales Team Analysis:**
                • Top performer: **{top_performer}**
                • Average performance: **{avg_performance:.0f}** appointments per rep
                • Team size: **{len(df)}** active representatives
                • Performance metrics enable targeted coaching and recognition
                """
        
        elif query_name == "Total Count":
            total = df.iloc[0, 0] if len(df) > 0 else 0
            return f"""
            **📊 Overall Statistics:**
            • Total appointments: **{total:,}** records processed
            • Comprehensive data across all branches and time periods
            • Complete dataset enables robust business intelligence analysis
            """
        
        else:
            return f"""
            **📋 Analysis Summary:**
            • Dataset contains **{len(df)}** records
            • Multi-dimensional analysis completed
            • Key performance indicators calculated
            • Insights support data-driven decision making
            """
            
    except Exception as e:
        return f"**Analysis Summary:** Data processed successfully with {len(df) if df is not None else 0} records."

# --- AI SERVICE STATUS FUNCTIONS ---
def create_ai_service_dashboard():
    """Create AI service status in sidebar"""
    st.sidebar.subheader("🤖 AI Service Status")
    
    if not OLLAMA_AVAILABLE:
        st.sidebar.error("❌ Ollama Not Installed")
        with st.sidebar.expander("📥 Installation Guide"):
            st.write("""
            **Install Ollama:**
            1. Visit: https://ollama.ai/download
            2. Install for your OS
            3. Run: `pip install ollama`
            4. Start: `ollama serve`
            5. Install model: `ollama pull codellama:7b`
            """)
        return {'service_running': False, 'status': 'not_installed'}
    
    service_status = check_ollama_service()
    # st.warning(service_status)
    if service_status['service_running']:
        if service_status['target_model_available']:
            st.sidebar.success(f"✅ AI Ready ({service_status['best_model']})")
        else:
            st.sidebar.warning("⚠️ No Models Available")
            st.sidebar.write("Available:", service_status['models_available'])
    else:
        st.sidebar.error("❌ Ollama Service Down")
        with st.sidebar.expander("🛠️ Quick Fix"):
            st.write("""
            **Start Ollama:**
            1. Open terminal
            2. Run: `ollama serve`
            3. Keep terminal open
            4. Refresh this page
            """)
    
    if st.sidebar.button("🔄 Refresh AI Status"):
        st.rerun()
    
    return service_status

# --- MAIN QUERY PROCESSING ---
def process_user_query(query_to_process, matched_tables, common_cols, use_ai=True):
    """Main query processing function"""
    
    if use_ai and OLLAMA_AVAILABLE:
        service_status = check_ollama_service()
        
        if service_status['service_running'] and service_status['target_model_available']:
            try:
                with st.spinner("🤖 AI is generating custom queries..."):
                    # prompt = generate_ai_prompt(query_to_process, matched_tables, common_cols)
                    prompt = generate_openai_prompt(query_to_process, matched_tables, common_cols)
                    # st.warning(prompt)
                    # ai_result, ai_error = query_llama_with_robust_timeout(prompt)
                    ai_result, ai_error = query_openai_with_robust_timeout(prompt)
 

                    # st.info(ai_result)
                    if ai_result and not ai_error:
                        queries = parse_ai_response(ai_result)
                        # queries = ai_result
                        # st.warning(queries)
                        
                        
                        if queries and len(queries) >= 2:
                            st.success(f"✅ AI generated {len(queries)} custom queries")
                            return queries, "ai_success", ai_result
                        else:
                            st.warning("⚠️ AI response incomplete. Using intelligent fallback...")
                            return create_intelligent_fallback_queries(query_to_process, matched_tables, common_cols), "ai_partial", ai_result
                    else:
                        st.warning(f"⚠️ AI error: {ai_error}. Using intelligent fallback...")
                        return create_intelligent_fallback_queries(query_to_process, matched_tables, common_cols), "ai_failed", None
                        
            except Exception as e:
                st.warning(f"⚠️ AI processing error: {str(e)}. Using fallback...")
                return create_intelligent_fallback_queries(query_to_process, matched_tables, common_cols), "ai_error", None
    
    # Use intelligent fallback
    if use_ai:
        st.info("🔧 AI not available. Using intelligent query generation...")
    else:
        st.info("📊 Using intelligent query system...")
    
    return create_intelligent_fallback_queries(query_to_process, matched_tables, common_cols), "fallback", None

# --- MAIN STREAMLIT APPLICATION ---
def main():
    """Main Streamlit application"""
    
    st.set_page_config(page_title="Appointments Analytics Dashboard", layout="wide", page_icon="📊")
    
    # Custom CSS
    st.markdown("""
    <style>
        .stTabs [data-baseweb="tab-list"] {
            gap: 2px;
        }
        .stTabs [data-baseweb="tab"] {
            height: 50px;
            background-color: rgba(240, 242, 246, 0.5);
            border-radius: 10px 10px 0 0;
            padding: 0 20px;
        }
        .stTabs [aria-selected="true"] {
            background-color: rgba(102, 126, 234, 0.1);
        }
    </style>
    """, unsafe_allow_html=True)
    
    st.title("📊 Appointments Analytics Dashboard")
    st.markdown("*Comprehensive insights from your appointment data with AI-powered analysis*")
    
    # Sidebar controls
    with st.sidebar:
        st.header("⚙️ Dashboard Controls")
        
        # Database connection test
        if st.button("🔍 Test Database Connection"):
            with st.spinner("Testing connection..."):
                try:
                    engine = get_engine()
                    with engine.connect() as conn:
                        result = conn.execute(text("SELECT 1 as test"))
                        st.success("✅ Database connected successfully!")
                except Exception as e:
                    st.error(f"❌ Database Error: {e}")
        
        st.divider()
        
        # AI service status
        service_status = create_ai_service_dashboard()
        
        st.divider()
        
        # Dashboard options
        use_ai = st.checkbox("🤖 Enable AI Query Generation", 
                            value=service_status.get('service_running', False) and OLLAMA_AVAILABLE)
        show_sql = st.checkbox("📝 Show SQL Queries", value=False)
        show_summaries = st.checkbox("📖 Show Analysis Summaries", value=True)
        auto_refresh = st.checkbox("🔄 Auto-refresh (30s)", value=False)
    
    # Initialize session state
    if 'custom_question' not in st.session_state:
        st.session_state.custom_question = ""
    
    # User query input
    st.subheader("💬 Ask Your Question")
    user_question = st.text_input(
        "Enter your question about appointments data:",
        value=st.session_state.custom_question,
        placeholder="e.g., 'Show me monthly trends for 2024' or 'Which sales rep performs best?'"
    )
    
    # Quick preset buttons
    st.subheader("🚀 Quick Analysis")
    col1, col2, col3, col4 = st.columns(4)
    
    with col1:
        if st.button("📅 Monthly Trends", use_container_width=True):
            st.session_state.custom_question = "Show me monthly appointment trends and patterns"
            st.rerun()
    
    with col2:
        if st.button("🏢 Branch Performance", use_container_width=True):
            st.session_state.custom_question = "Compare branch performance across all locations"
            st.rerun()
    
    with col3:
        if st.button("👥 Sales Team", use_container_width=True):
            st.session_state.custom_question = "Show top performing sales representatives"
            st.rerun()
    
    with col4:
        if st.button("📊 Complete Overview", use_container_width=True):
            st.session_state.custom_question = "Complete dashboard overview with all key metrics"
            st.rerun()
    
    # Process query
    query_to_process = user_question if user_question.strip() else "Complete dashboard overview with all key metrics"
    
    if query_to_process:
        start_time = time.time()
        
        try:
            # Get database schema
            with st.spinner("🔍 Analyzing database schema..."):
                all_tables = get_table_names()
                engine = get_engine()
                matched_tables, schema, table_columns, common_cols = match_schema_open(query_to_process, all_tables, engine)
            
            if not matched_tables:
                st.error("❌ No appointment tables found in database!")
                st.info("Make sure your database contains tables starting with 'appointments_'")
                st.stop()
            
            if not common_cols:
                st.error("❌ No common columns found across tables!")
                st.info("Tables must have matching column structure")
                st.stop()
            
            # Show database info
            with st.expander("🔍 Database Schema Information"):
                col1, col2 = st.columns(2)
                with col1:
                    st.write("**Matched Tables:**")
                    for table in matched_tables:
                        st.write(f"• {table}")
                with col2:
                    st.write("**Common Columns:**")
                    for col in common_cols:
                        st.write(f"• {col}")
            
            # Process queries
            queries, status, ai_response = process_user_query(query_to_process, matched_tables, common_cols, use_ai)
            with st.spinner("📡 Executing query..."):
            
            # st.warning(queries)
            # Calculate total appointments for KPI
             total_appointments = 0
            for title, sql in queries:
                # st.info(title)
                # st.warning(sql)
                if "total_appointments" in sql.lower() or ("count(*)" in sql.lower() and "group by" not in sql.lower()):
                    try:
                        df, error = execute_query_safely(sql, timeout=50000)
                        if df is not None and not df.empty and len(df.columns) > 0:
                            total_appointments = int(df.iloc[0, 0])
                            # st.info(total_appointments)
                            break
                    except:
                        pass
            
            # Display KPI metrics
            st.subheader("📈 Key Performance Indicators")
            kpi_col1, kpi_col2, kpi_col3, kpi_col4 = st.columns(4)
            
            with kpi_col1:
                st.markdown(create_kpi_metric(
                    "Total Appointments", 
                    f"{total_appointments:,}", 
                    "📅", 
                    "blue"
                ), unsafe_allow_html=True)
            
            with kpi_col2:
                st.markdown(create_kpi_metric(
                    "Active Branches", 
                    f"{len(matched_tables)}", 
                    "🏢", 
                    "green"
                ), unsafe_allow_html=True)
            
            with kpi_col3:
                st.markdown(create_kpi_metric(
                    "Data Fields", 
                    f"{len(common_cols)}", 
                    "💾", 
                    "orange"
                ), unsafe_allow_html=True)
            
            with kpi_col4:
                processing_time = time.time() - start_time
                st.markdown(create_kpi_metric(
                    "Processing Time", 
                    f"{processing_time:.1f}s", 
                    "⚡", 
                    "purple"
                ), unsafe_allow_html=True)
            
            st.divider()
            
            # Create dynamic tabs based on number of queries
            tab_names = []
            tab_icons = ["📊", "📈", "🏢", "👥", "📋"]
            
            for idx, (query_title, _) in enumerate(queries):
                icon = tab_icons[idx] if idx < len(tab_icons) else "📋"
                tab_names.append(f"{icon} {query_title}")
            
            tabs = st.tabs(tab_names)
            
            # Process each query in its respective tab
            for idx, (query_title, sql) in enumerate(queries):
                with tabs[idx]:
                    st.subheader(f"{query_title}")
                    
                    # Execute query with progress indicator
                    with st.spinner(f"Executing {query_title} analysis..."):
                        df, error = execute_query_safely(sql, timeout=30)
                    
                    if error:
                        st.error(f"❌ Query Error: {error}")
                        if show_sql:
                            st.code(sql, language='sql')
                        continue
                    
                    if df is None or df.empty:
                        st.info("📊 No data returned for this analysis")
                        if show_sql:
                            st.code(sql, language='sql')
                        continue
                    
                    # Create two columns for chart and summary
                    chart_col, summary_col = st.columns([2, 1])
                    
                    with chart_col:
                        # Create and display chart
                        fig = create_advanced_charts(df, query_title, query_title)
                        if fig:
                            st.plotly_chart(fig, use_container_width=True)
                        else:
                            st.dataframe(df, use_container_width=True)
                    
                    with summary_col:
                        # Show analysis summary
                        if show_summaries:
                            summary = create_summary_text(query_title, df)
                            st.markdown(summary)
                        
                        # Show data preview
                        st.markdown("**📋 Data Preview:**")
                        preview_df = df.head(5)
                        st.dataframe(preview_df, use_container_width=True)
                        
                        if len(df) > 5:
                            st.caption(f"Showing 5 of {len(df):,} total rows")
                        
                        # Download button for data
                        csv = df.to_csv(index=False)
                        st.download_button(
                            label="💾 Download Data",
                            data=csv,
                            file_name=f"{query_title.lower().replace(' ', '_')}_data.csv",
                            mime="text/csv",
                            use_container_width=True
                        )
                    
                    # Show SQL query if requested
                    if show_sql:
                        with st.expander("📝 View SQL Query"):
                            st.code(sql, language='sql')
                            
                            # Copy button for SQL
                            st.text_area("Copy SQL:", value=sql, height=100, key=f"sql_{idx}")
            
            # Debug section for AI responses
            if show_sql and ai_response and status.startswith('ai'):
                with st.expander("🔧 AI Response Debug"):
                    st.write(f"**Status:** {status}")
                    st.write(f"**Response Length:** {len(ai_response)} characters")
                    
                    # Check parsing
                    header_matches = re.findall(r'###\s*([^#\n]+?)\s*###', ai_response)
                    st.write(f"**Found Headers:** {header_matches}")
                    
                    select_matches = len(re.findall(r'SELECT\s+', ai_response, re.IGNORECASE))
                    st.write(f"**SELECT Statements:** {select_matches}")
                    
                    st.text_area("Raw AI Response:", value=ai_response, height=200)
            
            # Status message
            status_messages = {
                "ai_success": "🤖 Queries successfully generated by AI",
                "ai_partial": "⚠️ AI provided partial results, enhanced with intelligent fallbacks",
                "ai_failed": "📊 AI unavailable - using intelligent query generation",
                "ai_error": "📊 AI error - using intelligent query generation", 
                "fallback": "📊 Using intelligent query generation system"
            }
            
            st.info(status_messages.get(status, "📊 Analysis completed"))
            
        except Exception as e:
            st.error(f"❌ Dashboard Error: {str(e)}")
            
            # Detailed error information
            with st.expander("🔧 Error Details"):
                st.write("**Error Type:**", type(e).__name__)
                st.write("**Error Message:**", str(e))
                
                # Show database tables for debugging
                try:
                    tables = get_table_names()
                    st.write("**Available Tables:**")
                    appointment_tables = [t for t in tables if 'appointment' in t.lower()]
                    if appointment_tables:
                        for table in appointment_tables:
                            st.write(f"• {table}")
                    else:
                        st.write("No appointment tables found")
                        st.write("All tables:", tables[:10])  # Show first 10 tables
                except Exception as debug_e:
                    st.write(f"Could not fetch table information: {debug_e}")
    
    # Auto-refresh functionality
    if auto_refresh:
        time.sleep(30)
        st.rerun()
    
    # Footer
    st.markdown("---")
    footer_col1, footer_col2, footer_col3 = st.columns(3)
    
    with footer_col1:
        st.markdown("**🚀 Dashboard Features:**")
        st.markdown("• AI-powered query generation")
        st.markdown("• Real-time data analysis")
        st.markdown("• Interactive visualizations")
        st.markdown("• Intelligent fallback system")
    
    with footer_col2:
        st.markdown("**📊 Data Sources:**")
        try:
            tables = get_table_names()
            appointment_tables = [t for t in tables if t.startswith("appointments_")]
            st.markdown(f"• {len(appointment_tables)} appointment tables")
            st.markdown(f"• Multi-branch data coverage")
            st.markdown(f"• Historical trend analysis")
            st.markdown(f"• Comprehensive metrics")
        except:
            st.markdown("• Database connection required")
            st.markdown("• Multi-table support")
            st.markdown("• Historical analysis")
    
    with footer_col3:
        st.markdown("**⚙️ System Status:**")
        st.markdown(f"• Last updated: {datetime.now().strftime('%H:%M:%S')}")
        
        # AI status indicator
        if OLLAMA_AVAILABLE:
            service_status = check_ollama_service()
            if service_status['service_running']:
                st.markdown("• AI Status: ✅ Active")
            else:
                st.markdown("• AI Status: ⚠️ Offline")
        else:
            st.markdown("• AI Status: ❌ Not installed")
        
        st.markdown("• Mode: Production Ready")
    
    st.markdown("---")
    st.markdown("*Appointments Analytics Dashboard • Built with Streamlit & Enhanced AI Integration*")

if __name__ == "__main__":
    main()



    #  #####################################################
    #          for title, sql in queries: 
    #           st.warning(sql)
    #           result = run_query(sql)

    #          if isinstance(result, pd.DataFrame):
    #                 st.success("✅ Query executed successfully")
    #                 st.dataframe(result)

    #                 if not result.empty:
    #                     st.markdown("### 📄 Summary")
    #                     summary_prompt = f"""
    #         The user asked:

            

    #         Here are the first few rows of the SQL result:

    #         {result.head(10).to_csv(index=False)}

    #         Summarize the results in 3-5 bullet points in plain English.
    #         """
    #                     summary = query_llama_with_robust_timeout(summary_prompt)
    #                     st.markdown(summary)

    #                     st.markdown("### 📊 Chart.js Dashboard")
    #                     numeric_cols = result.select_dtypes(include='number').columns.tolist()
    #                     category_cols = result.select_dtypes(exclude='number').columns.tolist()
                        
    #                     if numeric_cols and category_cols:
    #                         for i, (num_col, cat_col) in enumerate(zip(numeric_cols, category_cols)):
    #                             st.markdown(f"#### {num_col} by {cat_col}")
    #                             chart_data = result[[cat_col, num_col]].dropna()
    #                             # render_chartjs_bar_chart(chart_data, cat_col, num_col, f"chart{i}")
    #          else:
    #                 st.error("❌ SQL Error")
    #                 st.text(result)
    #                 if not queries:
    #                     st.error("❌ No queries were generated. Please check your database connection.")
    #                     st.stop()
    #         #####################################################