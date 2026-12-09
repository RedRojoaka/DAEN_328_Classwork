import os
import sys

import pandas as pd
import psycopg2
from psycopg2 import sql


TABLES = (
    "divisions", "departments", "jobtitles", "divisionlocations",
    "jobdescriptions", "personaldetails", "employeedetails",
)


def database_settings():
    # Compose supplies these values; no credentials are stored in this script.
    return {
        "dbname": os.environ["DB_NAME"],
        "user": os.environ["DB_USER"],
        "password": os.environ["DB_PASSWORD"],
        "host": os.environ["DB_HOST"],
        "port": os.environ["DB_PORT"],
        "connect_timeout": 10,
    }


def prepare_employees(csv_file):
    """Keep the cleaning and rejection rules from the Assignment 5 notebook."""
    df = pd.read_csv(csv_file, dtype=str)
    for column in df.columns:
        df[column] = df[column].str.strip()

    df["Birthdate"] = pd.to_datetime(
        df["Birthdate"], format="%m/%d/%Y", errors="coerce"
    ).dt.date
    df["Salary"] = pd.to_numeric(df["Salary"], errors="coerce").astype("float64").round(2)
    df["EmployeeID"] = pd.to_numeric(df["EmployeeID"], errors="coerce")

    print("Birthdates that could not be read:", df["Birthdate"].isna().sum())
    print("Salaries that could not be read:", df["Salary"].isna().sum())
    print("EmployeeIDs that could not be read:", df["EmployeeID"].isna().sum())

    invalid = (
        df["Birthdate"].isna()
        | df["Salary"].isna()
        | (df["Salary"] <= 0)
        | df["EmployeeID"].isna()
        | (df["EmployeeID"] % 1 != 0)
    )
    for column in ["Name", "SocialSecurity", "Department", "JobTitle", "Division"]:
        invalid = invalid | df[column].isna() | (df[column] == "")

    rejects = df[invalid].copy()
    good = df[~invalid].copy()
    good["EmployeeID"] = good["EmployeeID"].astype("int64")
    print("Rows read:", len(df))
    print("Good rows:", len(good))
    print("Rejected rows:", len(rejects))
    return good, rejects


def table_counts(cur):
    counts = {}
    for table in TABLES:
        cur.execute(sql.SQL("SELECT COUNT(*) FROM public.{}").format(sql.Identifier(table)))
        counts[table] = cur.fetchone()[0]
    return counts


def expected_counts(good):
    return {
        "divisions": int(good["Division"].nunique()),
        "departments": int(good["Department"].nunique()),
        "jobtitles": int(good["JobTitle"].nunique()),
        "divisionlocations": int(good["Division"].nunique()),
        "jobdescriptions": len(good[["JobTitle", "Division"]].drop_duplicates()),
        "personaldetails": int(good["SocialSecurity"].nunique()),
        "employeedetails": int(good["EmployeeID"].nunique()),
    }


def clean(value):
    # Turn pandas blanks into None (SQL NULL) and numpy numbers into plain Python numbers.
    if pd.isna(value):
        return None
    if hasattr(value, "item"):
        return value.item()
    return value


def load_employees(good, db_params):
    conn = psycopg2.connect(**db_params)
    try:
        with conn:                      # One transaction: all or nothing (Like in the guide)
            with conn.cursor() as cur:
                before = table_counts(cur)
                # --- Loading all 7 tables, lookup tables first, employeedetails last ---
                # 1. Divisions
                for division in good["Division"].unique():
                    cur.execute(
                        "INSERT INTO divisions (divtype) VALUES (%s) "
                        "ON CONFLICT (divtype) DO NOTHING;",
                        (clean(division),)
                    )

                # 2. Departments
                departments = good[["Department", "DepartmentDescription"]].drop_duplicates("Department")

                for _, row in departments.iterrows():
                    cur.execute(
                        "INSERT INTO departments (departmentname, departmentdescription) VALUES (%s, %s) "
                        "ON CONFLICT (departmentname) DO NOTHING;",
                        (clean(row['Department']), clean(row["DepartmentDescription"]))
                    )

                # 3. Job Titles
                for job in good["JobTitle"].unique():
                    cur.execute(
                        "INSERT INTO jobtitles (jobtitle) VALUES (%s) "
                        "ON CONFLICT (jobtitle) DO NOTHING;",
                        (clean(job),)
                    )
                # Retreving generated IDs 
                cur.execute("SELECT divtype, divisionid FROM divisions;")
                division_ids = dict(cur.fetchall())

                cur.execute("SELECT departmentname, departmentid FROM departments;")
                department_ids = dict(cur.fetchall())

                cur.execute("SELECT jobtitle, jobtitleid FROM jobtitles;")
                jobtitle_ids = dict(cur.fetchall())

                # 4. Division Locations
                locations = good[
                    ["Division", "DivStreetAddress", "DivCity",
                     "DivState", "DivZip", "DivisionPhone"]
                    ].drop_duplicates("Division")

                for _, row in locations.iterrows():
                    div_id = division_ids[row["Division"]]

                    cur.execute(
                        '''INSERT INTO divisionlocations 
                            (divisionid, divstreet, divcity, divstate, divzip, divisionphone)
                           SELECT %s, %s, %s, %s, %s, %s
                           WHERE NOT EXISTS (SELECT 1 FROM divisionlocations WHERE divisionid = %s
                           );''',
                        (clean(div_id), clean(row["DivStreetAddress"]), clean(row["DivCity"]),
                         clean(row["DivState"]), clean(row["DivZip"]), clean(row["DivisionPhone"]),
                         clean(div_id)
                        )
                    )    

                # 5. Job Descriptions
                job_descriptions = good[
                    ["JobTitle", "Division", "JobDescription"]
                    ].drop_duplicates(["JobTitle", "Division"])

                for _, row in job_descriptions.iterrows():
                    job_id = jobtitle_ids[row["JobTitle"]]
                    div_id = division_ids[row["Division"]]

                    cur.execute(
                        '''INSERT INTO jobdescriptions 
                            (jobtitleid, divisionid, description)
                           SELECT %s, %s, %s
                           WHERE NOT EXISTS (SELECT 1 FROM jobdescriptions WHERE jobtitleid = %s AND divisionid = %s
                           );''',
                        (clean(job_id), clean(div_id), clean(row["JobDescription"]),
                         clean(job_id), clean(div_id)
                        )
                    )

                # 6. Personal Details
                personal = good[
                    ["SocialSecurity", "Name", "HighestDegree", "Email", "PhoneNumber", "Birthdate", "PerStreetAddress", "PerCity", "PerState", "PerZip"]
                ].drop_duplicates("SocialSecurity")

                for _, row in personal.iterrows():
                    cur.execute(
                        '''INSERT INTO personaldetails
                            (ssn, name, highestdegree, email, phonenumber, birthdate, 
                            perstreet, percity, perstate, perzip)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                           ON CONFLICT (ssn) DO NOTHING;''',
                        (clean(row["SocialSecurity"]), clean(row["Name"]), clean(row["HighestDegree"]),
                         clean(row["Email"]), clean(row["PhoneNumber"]), clean(row["Birthdate"]),
                         clean(row["PerStreetAddress"]), clean(row["PerCity"]), clean(row["PerState"]), clean(row["PerZip"])
                        )
                    )

                # 7. Employee Details
                for _, row in good.iterrows():

                    dep_id = department_ids[row["Department"]]
                    job_id = jobtitle_ids[row["JobTitle"]]
                    div_id = division_ids[row["Division"]]

                    cur.execute(
                        '''INSERT INTO employeedetails
                            (employeeid, ssn, departmentid, jobtitleid, divisionid, salary)
                           SELECT %s, %s, %s, %s, %s, %s
                           WHERE NOT EXISTS (SELECT 1 FROM employeedetails WHERE employeeid = %s
                           );''',
                        (clean(row["EmployeeID"]), clean(row["SocialSecurity"]), clean(dep_id),
                         clean(job_id), clean(div_id), clean(row["Salary"]),
                         clean(row["EmployeeID"])
                        )
                    )    
                
                
                after = table_counts(cur)
                expected = expected_counts(good)
                if after != expected:
                    raise ValueError(
                        f"Table counts do not match the CSV: expected={expected}, actual={after}"
                    )

                cur.execute("SELECT COUNT(*) FROM employeedetails WHERE salary = 'NaN';")
                if cur.fetchone()[0] != 0:
                    raise ValueError("NaN salary found; rolling back the load.")

        print("Load finished and committed successfully.")
        return before, after
    finally:
        conn.close()


def main():
    good, rejects = prepare_employees(os.environ.get("CSV_FILE", "/data/Cleaned_data.csv"))
    # /data is read-only. Save rejects inside the loader container instead.
    rejects.to_csv("rejects_employees.csv", index=False)
    if good.empty:
        raise ValueError("No valid employee rows remain; the dashboard must not start.")
    before, after = load_employees(good, database_settings())
    report = pd.DataFrame(
        [{"table": table, "before": before[table], "after": after[table],
          "added": after[table] - before[table]} for table in TABLES]
    )
    print("\nTable reconciliation:")
    print(report.to_string(index=False))
    print("\nLOAD SUCCEEDED: all seven table counts match the CSV.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"LOAD FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
