import os

import pandas as pd
import plotly.express as px
import streamlit as st
from sqlalchemy import URL, create_engine, text

# Database configuration supplied by Compose from .env.
DB_NAME = os.environ["DB_NAME"]
DB_USER = os.environ["DB_USER"]
DB_PASSWORD = os.environ["DB_PASSWORD"]
DB_HOST = os.environ["DB_HOST"]
DB_PORT = os.environ["DB_PORT"]

# Streamlit page configuration
st.set_page_config(
    page_title="EmployeeDB Dashboard",
    layout="wide"
)

st.title("EmployeeDB Dashboard")

# 1. Database connection
@st.cache_resource
def get_engine():
    # URL.create handles special characters in the password without manual escaping.
    url = URL.create(
        "postgresql+psycopg2", username=DB_USER, password=DB_PASSWORD,
        host=DB_HOST, port=int(DB_PORT), database=DB_NAME,
    )
    return create_engine(url, pool_pre_ping=True)

# 2. Query helper
@st.cache_data(ttl=600)
def run_query(sql, params=None):
    with get_engine().connect() as conn:
        return pd.read_sql(text(sql), conn, params=params)


# 3. Sidebar filters

all_divisions = run_query(
    "SELECT divtype FROM divisions ORDER BY divtype;"
)["divtype"].tolist()

all_departments = run_query(
    "SELECT departmentname FROM departments ORDER BY departmentname;"
)["departmentname"].tolist()

salary_limits = run_query(
    "SELECT MIN(salary) AS min_salary, MAX(salary) AS max_salary "
    "FROM employeedetails;"
)

min_salary = float(salary_limits.loc[0, "min_salary"])
max_salary = float(salary_limits.loc[0, "max_salary"])

st.sidebar.header("Filters")

chosen_divisions = st.sidebar.multiselect(
    "Divisions",
    all_divisions,
    default=all_divisions
)

chosen_department = st.sidebar.selectbox(
    "Department",
    ["All"] + all_departments
)

chosen_salary = st.sidebar.slider(
    "Salary Range ($)",
    min_value=min_salary,
    max_value=max_salary,
    value=(min_salary, max_salary),
    step=0.01
)

if not chosen_divisions:
    st.warning("Please select at least one division.")
    st.stop()



# Shared SQL filters
FILTER_SQL = """
FROM employeedetails e
JOIN personaldetails p ON e.ssn = p.ssn
JOIN departments d ON e.departmentid = d.departmentid
JOIN jobtitles j ON e.jobtitleid = j.jobtitleid
JOIN divisions v ON e.divisionid = v.divisionid
WHERE v.divtype = ANY(:divisions)
  AND (:department = 'All' OR d.departmentname = :department)
  AND e.salary BETWEEN :min_salary AND :max_salary
"""

params = {
    "divisions": chosen_divisions,
    "department": chosen_department,
    "min_salary": chosen_salary[0],
    "max_salary": chosen_salary[1]
}


# 4. KPI Row
kpi = run_query(
    """SELECT
       COUNT(*) AS headcount,
       ROUND(AVG(e.salary), 2) AS average_salary,
       PERCENTILE_CONT(0.5) WITHIN GROUP
           (ORDER BY e.salary::double precision) AS median_salary
    """ + FILTER_SQL,
    params
)

if int(kpi.loc[0, "headcount"]) == 0:
    st.info("No employees match the selected filters.")
    st.stop()

c1, c2, c3 = st.columns(3)

c1.metric("Headcount", f"{kpi.loc[0, 'headcount']:,}")
c2.metric("Average Salary", f"${kpi.loc[0, 'average_salary']:,.2f}")
c3.metric("Median Salary", f"${kpi.loc[0, 'median_salary']:,.2f}")


# 5. Headcount by Department
st.subheader("Headcount by Department")

dept_headcount = run_query(
    """SELECT d.departmentname AS department,
              COUNT(e.emp_id) AS headcount
    """ + FILTER_SQL + """
    GROUP BY d.departmentname
    ORDER BY headcount DESC;
    """,
    params
)

fig_dept = px.bar(
    dept_headcount,
    x="department",
    y="headcount",
    title="Employee Headcount by Department",
    labels={
        "department": "Department",
        "headcount": "Number of Employees"
    }
)

st.plotly_chart(fig_dept, use_container_width=True)



# 6. Salary Distribution by Division
st.subheader("Salary Distribution by Division")

salary_distribution = run_query(
    """SELECT v.divtype AS division,
              e.salary
    """ + FILTER_SQL,
    params
)

fig_salary = px.box(
    salary_distribution,
    x="division",
    y="salary",
    points="outliers",
    title="Salary Distribution by Division",
    labels={
        "division": "Division",
        "salary": "Salary ($)"
    }
)

st.plotly_chart(fig_salary, use_container_width=True)



# 7. Average Salary by Age Band
st.subheader("Average Salary by Age Band")

age_data = run_query(
    """WITH ages AS (
        SELECT e.salary,
               EXTRACT(YEAR FROM AGE(CURRENT_DATE, p.birthdate)) AS age_years
    """ + FILTER_SQL + """
        AND p.birthdate IS NOT NULL
    ),
    age_groups AS (
        SELECT salary,
            CASE
                WHEN age_years < 30 THEN 'Under 30'
                WHEN age_years < 40 THEN '30-39'
                WHEN age_years < 50 THEN '40-49'
                WHEN age_years < 60 THEN '50-59'
                ELSE '60+'
            END AS age_band,
            CASE
                WHEN age_years < 30 THEN 1
                WHEN age_years < 40 THEN 2
                WHEN age_years < 50 THEN 3
                WHEN age_years < 60 THEN 4
                ELSE 5
            END AS band_order
        FROM ages
    )
    SELECT age_band,
           COUNT(*) AS headcount,
           ROUND(AVG(salary), 2) AS average_salary
    FROM age_groups
    GROUP BY age_band, band_order
    ORDER BY band_order;
    """,
    params
)

fig_age = px.bar(
    age_data,
    x="age_band",
    y="average_salary",
    text="headcount",
    title="Average Salary by Age Band",
    labels={
        "age_band": "Age Band",
        "average_salary": "Average Salary ($)",
        "headcount": "Number of Employees"
    },
    category_orders={
        "age_band": ["Under 30", "30-39", "40-49", "50-59", "60+"]
    }
)

fig_age.update_traces(
    texttemplate="n=%{text}",
    textposition="outside"
)

st.plotly_chart(fig_age, use_container_width=True)



# 8. Top 10 Job Titles by Average Salary
st.subheader("Top 10 Job Titles by Average Salary")

top_jobs = run_query(
    """SELECT j.jobtitle,
              ROUND(AVG(e.salary), 2) AS average_salary
    """ + FILTER_SQL + """
    GROUP BY j.jobtitle
    ORDER BY AVG(e.salary) DESC
    LIMIT 10;
    """,
    params
)

fig_jobs = px.bar(
    top_jobs,
    x="average_salary",
    y="jobtitle",
    orientation="h",
    title="Top 10 Job Titles by Average Salary",
    labels={
        "jobtitle": "Job Title",
        "average_salary": "Average Salary ($)"
    }
)

fig_jobs.update_layout(
    yaxis=dict(categoryorder="total ascending")
)

st.plotly_chart(fig_jobs, use_container_width=True)


# 9. Employee Details Table
with st.expander("Employee Details"):
    employees = run_query(
        """SELECT p.name,
                  j.jobtitle AS job_title,
                  d.departmentname AS department,
                  v.divtype AS division,
                  e.salary
        """ + FILTER_SQL + """
        ORDER BY e.salary DESC;
        """,
        params
    )

    st.dataframe(
        employees,
        use_container_width=True,
        hide_index=True
    )

    st.caption(f"Total employees displayed: {len(employees):,}")

