import os
import streamlit as st
import pandas as pd
import plotly.express as px
from sqlalchemy import create_engine
from dotenv import load_dotenv

load_dotenv()

st.set_page_config(
    page_title="GradeGenius Comprehensive Analytics Platform",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Custom CSS to guarantee top metric titles and values are never clipped
st.markdown("""
<style>
    .block-container {
        padding-top: 2rem !important;
        padding-bottom: 2rem !important;
    }
    div[data-testid="stMetric"] {
        background: rgba(255, 255, 255, 0.04);
        border: 1px solid rgba(255, 255, 255, 0.1);
        padding: 16px 20px;
        border-radius: 14px;
    }
    div[data-testid="stMetricLabel"] {
        font-size: 0.95rem !important;
        font-weight: 600 !important;
        margin-bottom: 4px !important;
    }
    div[data-testid="stMetricValue"] {
        font-size: 2.2rem !important;
        font-weight: 800 !important;
    }
</style>
""", unsafe_allow_html=True)

# --- Database Connection Pool ---
@st.cache_resource
def get_engine():
    user = os.getenv("DB_USER")
    pwd  = os.getenv("DB_PASSWORD")
    host = os.getenv("DB_HOST", "127.0.0.1")
    port = os.getenv("DB_PORT", "3306")
    db   = os.getenv("DB_NAME", "studyzone")
    return create_engine(f"mysql+pymysql://{user}:{pwd}@{host}:{port}/{db}", pool_recycle=3600)

engine = get_engine()

# --- Sidebar Controls ---
st.sidebar.header("Global Controls & Filters")
refresh_rate = st.sidebar.selectbox("Live Cache Refresh (seconds)", [5, 15, 30, 60, 300], index=1)

@st.cache_data(ttl=refresh_rate)
def fetch_filter_metadata():
    query_grades = "SELECT DISTINCT grade FROM subjects WHERE grade IS NOT NULL ORDER BY grade ASC;"
    query_subjects = "SELECT DISTINCT name FROM subjects ORDER BY name ASC;"
    grades = pd.read_sql(query_grades, engine)["grade"].dropna().tolist()
    subjects = pd.read_sql(query_subjects, engine)["name"].tolist()
    return grades, subjects

available_grades, all_subject_names = fetch_filter_metadata()

selected_grades = st.sidebar.multiselect(
    "Grade Levels",
    options=available_grades or [8, 9, 10, 11, 12],
    default=available_grades or [8, 9, 10, 11, 12]
)

selected_subjects = st.sidebar.multiselect(
    "Filter Subjects",
    options=all_subject_names,
    default=[]
)

if st.sidebar.button("🔄 Clear Cache & Force Refresh", use_container_width=True):
    st.cache_data.clear()
    st.rerun()

# --- Pipeline 1: Platform User & Student Demographics Overview ---
@st.cache_data(ttl=refresh_rate)
def fetch_platform_user_demographics():
    query = """
        SELECT 
            COUNT(*) AS total_registered_students,
            SUM(CASE WHEN is_active = 1 THEN 1 ELSE 0 END) AS active_accounts,
            SUM(CASE WHEN last_seen >= NOW() - INTERVAL 30 DAY THEN 1 ELSE 0 END) AS active_30d_visitors,
            SUM(CASE WHEN last_seen IS NULL THEN 1 ELSE 0 END) AS never_logged_in_count,
            (SELECT COUNT(DISTINCT student_id) FROM student_quiz_results) AS quiz_takers_count,
            (SELECT COUNT(DISTINCT student_id) FROM student_exam_results) AS exam_takers_count
        FROM users
        WHERE role = 'student';
    """
    return pd.read_sql(query, engine)

# --- Pipeline 2: Student Roster (Quizzes + Exam Results) ---
@st.cache_data(ttl=refresh_rate)
def fetch_active_student_roster():
    query = """
        SELECT 
            u.id AS student_id,
            CONCAT(COALESCE(u.first_name, ''), ' ', COALESCE(u.last_name, '')) AS full_name,
            u.grade,
            u.school_id,
            u.current_points,
            COUNT(DISTINCT r.id) AS quizzes_taken,
            COALESCE(ROUND(AVG((r.score / NULLIF(r.total_questions, 0)) * 100), 1), 0.0) AS avg_quiz_score,
            COUNT(DISTINCT ex.id) AS exams_completed,
            COALESCE(ROUND(AVG(ex.percentage), 1), 0.0) AS avg_exam_percentage,
            COUNT(DISTINCT er.id) AS exam_responses_submitted,
            SUM(CASE WHEN er.submitted_text IS NULL OR TRIM(er.submitted_text) = '' THEN 1 ELSE 0 END) AS blank_exam_responses,
            COALESCE(SUM(er.marks_earned), 0) AS total_exam_marks
        FROM users u
        LEFT JOIN student_quiz_results r ON u.id = r.student_id
        LEFT JOIN student_exam_results ex ON u.id = ex.student_id
        LEFT JOIN student_exam_responses er ON u.id = er.student_id
        WHERE u.role = 'student'
        GROUP BY u.id, u.first_name, u.last_name, u.grade, u.school_id, u.current_points
        HAVING quizzes_taken > 0 OR exams_completed > 0 OR exam_responses_submitted > 0
        ORDER BY exams_completed DESC, quizzes_taken DESC;
    """
    return pd.read_sql(query, engine)

# --- Pipeline 3: Subject Curriculum & Assessment Inventory ---
@st.cache_data(ttl=refresh_rate)
def fetch_curriculum_coverage():
    query = """
        SELECT 
            s.name AS subject_name,
            s.grade,
            COALESCE(q_agg.quizzes_created, 0) AS quizzes_created,
            COALESCE(q_agg.quiz_attempts, 0) AS quiz_attempts,
            COALESCE(p_agg.total_past_papers, 0) AS total_past_papers,
            COALESCE(sq_agg.total_questions_available, 0) AS total_questions_available,
            COALESCE(ex_agg.exam_attempts_recorded, 0) AS exam_attempts_recorded,
            COALESCE(er_agg.exam_responses_recorded, 0) AS exam_responses_recorded
        FROM subjects s
        LEFT JOIN (
            SELECT q.subject_id, COUNT(DISTINCT q.id) AS quizzes_created, COUNT(r.id) AS quiz_attempts
            FROM quizzes q
            LEFT JOIN student_quiz_results r ON q.id = r.quiz_id
            GROUP BY q.subject_id
        ) q_agg ON s.id = q_agg.subject_id
        LEFT JOIN (
            SELECT subject_id, COUNT(id) AS total_past_papers
            FROM past_papers
            GROUP BY subject_id
        ) p_agg ON s.id = p_agg.subject_id
        LEFT JOIN (
            SELECT subject_id, COUNT(id) AS total_questions_available
            FROM staged_exam_questions
            WHERE status = 'approved'
            GROUP BY subject_id
        ) sq_agg ON s.id = sq_agg.subject_id
        LEFT JOIN (
            SELECT pp.subject_id, COUNT(ex.id) AS exam_attempts_recorded
            FROM past_papers pp
            JOIN student_exam_results ex ON pp.id = ex.paper_id
            GROUP BY pp.subject_id
        ) ex_agg ON s.id = ex_agg.subject_id
        LEFT JOIN (
            SELECT pp.subject_id, COUNT(er.id) AS exam_responses_recorded
            FROM past_papers pp
            JOIN student_exam_results ex ON pp.id = ex.paper_id
            JOIN student_exam_responses er ON ex.id = er.attempt_id
            GROUP BY pp.subject_id
        ) er_agg ON s.id = er_agg.subject_id
        ORDER BY (COALESCE(q_agg.quiz_attempts, 0) + COALESCE(ex_agg.exam_attempts_recorded, 0)) DESC, 
                 quizzes_created DESC, 
                 s.name ASC;
    """
    return pd.read_sql(query, engine)

# --- Pipeline 4: Past Exam Papers Database Inventory ---
@st.cache_data(ttl=refresh_rate)
def fetch_past_papers_summary():
    query = """
        SELECT 
            pp.id AS paper_id,
            s.name AS subject_name,
            pp.year,
            pp.paper_number,
            pp.title AS paper_title,
            COUNT(DISTINCT ex.id) AS total_exam_completions,
            COALESCE(ROUND(AVG(ex.percentage), 1), 0.0) AS avg_percentage_score,
            COUNT(DISTINCT er.id) AS total_student_responses,
            SUM(CASE WHEN er.submitted_text IS NULL OR TRIM(er.submitted_text) = '' THEN 1 ELSE 0 END) AS blank_responses,
            ROUND((SUM(CASE WHEN er.submitted_text IS NULL OR TRIM(er.submitted_text) = '' THEN 1 ELSE 0 END) / NULLIF(COUNT(DISTINCT er.id), 0)) * 100, 1) AS blank_rate_pct
        FROM past_papers pp
        JOIN subjects s ON pp.subject_id = s.id
        LEFT JOIN student_exam_results ex ON pp.id = ex.paper_id
        LEFT JOIN student_exam_responses er ON ex.id = er.attempt_id
        GROUP BY pp.id, s.name, pp.year, pp.paper_number, pp.title
        ORDER BY total_exam_completions DESC, pp.year DESC;
    """
    return pd.read_sql(query, engine)

# --- Pipeline 5: Combined Daily Activity Trends ---
@st.cache_data(ttl=refresh_rate)
def fetch_daily_activity():
    query = """
        SELECT 
            activity_date,
            SUM(quiz_count) AS total_quizzes,
            SUM(exam_count) AS total_exams,
            COUNT(DISTINCT student_id) AS unique_learners
        FROM (
            SELECT 
                DATE(completed_at) AS activity_date,
                student_id,
                1 AS quiz_count,
                0 AS exam_count
            FROM student_quiz_results
            WHERE completed_at >= NOW() - INTERVAL 30 DAY
            
            UNION ALL
            
            SELECT 
                DATE(completed_at) AS activity_date,
                student_id,
                0 AS quiz_count,
                1 AS exam_count
            FROM student_exam_results
            WHERE completed_at >= NOW() - INTERVAL 30 DAY
        ) combined_events
        GROUP BY activity_date
        ORDER BY activity_date ASC;
    """
    return pd.read_sql(query, engine)

# --- Pipeline 6: Student Onboarding, Acquisition & Registration Dates ---
@st.cache_data(ttl=refresh_rate)
def fetch_student_onboarding():
    query = """
        SELECT 
            u.id AS student_id,
            CONCAT(COALESCE(u.first_name, ''), ' ', COALESCE(u.last_name, '')) AS full_name,
            u.email,
            u.grade,
            u.school_id,
            u.is_active,
            u.last_seen,
            u.created_at,
            DATE(u.created_at) AS registration_date
        FROM users u
        WHERE u.role = 'student'
          AND u.created_at IS NOT NULL
        ORDER BY u.created_at DESC;
    """
    return pd.read_sql(query, engine)

# --- Pipeline 7: Student Timing & Question Pacing Analytics ---
@st.cache_data(ttl=refresh_rate)
def fetch_exam_duration_analytics():
    query = """
        SELECT 
            es.id AS session_id,
            es.student_id,
            CONCAT(COALESCE(u.first_name, ''), ' ', COALESCE(u.last_name, '')) AS student_name,
            u.grade,
            pp.id AS paper_id,
            pp.title AS paper_title,
            s.name AS subject_name,
            es.duration_minutes AS allocated_duration_mins,
            es.started_at,
            es.completed_at,
            TIMESTAMPDIFF(SECOND, es.started_at, es.completed_at) AS time_taken_seconds,
            ROUND(TIMESTAMPDIFF(SECOND, es.started_at, es.completed_at) / 60, 1) AS time_taken_minutes,
            COALESCE(res_cnt.total_questions_attempted, 0) AS total_questions_attempted,
            ROUND(
                TIMESTAMPDIFF(SECOND, es.started_at, es.completed_at) / 
                NULLIF(res_cnt.total_questions_attempted, 0), 
                1
            ) AS avg_seconds_per_question,
            ser.score,
            ser.total_marks,
            ser.percentage AS score_percentage,
            es.status
        FROM exam_sessions es
        JOIN users u ON es.student_id = u.id
        JOIN past_papers pp ON es.paper_id = pp.id
        JOIN subjects s ON pp.subject_id = s.id
        LEFT JOIN student_exam_results ser ON ser.id = (
            SELECT r.id FROM student_exam_results r
            WHERE r.student_id = es.student_id 
              AND r.paper_id = es.paper_id
              AND r.completed_at >= es.started_at
            ORDER BY r.id DESC
            LIMIT 1
        )
        LEFT JOIN (
            SELECT attempt_id, COUNT(*) AS total_questions_attempted
            FROM student_exam_responses
            GROUP BY attempt_id
        ) res_cnt ON ser.id = res_cnt.attempt_id
        WHERE es.status = 'completed' AND es.completed_at IS NOT NULL
        ORDER BY es.completed_at DESC;
    """
    return pd.read_sql(query, engine)

# --- App Render ---
st.title("GradeGenius Comprehensive Analytics Platform")
st.markdown("Real-time monitoring of student acquisition, pacing, and curriculum engagement.")

try:
    df_demo       = fetch_platform_user_demographics()
    df_roster     = fetch_active_student_roster()
    df_curriculum = fetch_curriculum_coverage()
    df_papers     = fetch_past_papers_summary()
    df_activity   = fetch_daily_activity()
    df_onboarding = fetch_student_onboarding()
    df_pacing     = fetch_exam_duration_analytics()

    # Apply Sidebar Filters
    if selected_grades:
        if not df_curriculum.empty and "grade" in df_curriculum.columns:
            df_curriculum = df_curriculum[df_curriculum["grade"].isin(selected_grades)]
        if not df_roster.empty and "grade" in df_roster.columns:
            df_roster = df_roster[df_roster["grade"].isin(selected_grades)]
        if not df_onboarding.empty and "grade" in df_onboarding.columns:
            df_onboarding = df_onboarding[df_onboarding["grade"].isin(selected_grades)]
        if not df_pacing.empty and "grade" in df_pacing.columns:
            df_pacing = df_pacing[df_pacing["grade"].isin(selected_grades)]

    if selected_subjects:
        if not df_curriculum.empty and "subject_name" in df_curriculum.columns:
            df_curriculum = df_curriculum[df_curriculum["subject_name"].isin(selected_subjects)]
        if not df_papers.empty and "subject_name" in df_papers.columns:
            df_papers = df_papers[df_papers["subject_name"].isin(selected_subjects)]
        if not df_pacing.empty and "subject_name" in df_pacing.columns:
            df_pacing = df_pacing[df_pacing["subject_name"].isin(selected_subjects)]

    # Global KPI Cards
    total_reg     = df_demo["total_registered_students"].iloc[0] if not df_demo.empty else 0
    active_cohort = len(df_roster)
    total_quizzes = df_curriculum["quiz_attempts"].sum() if not df_curriculum.empty else 0
    total_exams   = df_roster["exams_completed"].sum() if (not df_roster.empty and "exams_completed" in df_roster.columns) else 0

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Registered Students", f"{total_reg:,}")
    col2.metric("Active Submitting Students", f"{active_cohort:,}")
    col3.metric("Total Quiz Submissions", f"{total_quizzes:,}")
    col4.metric("NSC Exams Completed", f"{total_exams:,}")

    # Tabs
    tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs([
        "Curriculum & Subject Coverage",
        "Student Engagement Roster",
        "Past Exam Papers Inventory",
        "Pacing & Time Analysis",
        "Daily Assessment Activity",
        "Student Onboarding & Growth"
    ])

    with tab1:
        st.subheader("All-Subjects Readiness: Content Creation vs. Student Activity")
        if not df_curriculum.empty:
            fig_cov = px.bar(
                df_curriculum,
                x="subject_name",
                y=["quiz_attempts", "quizzes_created", "exam_attempts_recorded"],
                barmode="group",
                labels={"value": "Count", "subject_name": "Subject"},
                title="Curriculum Activity (Quizzes Created vs Attempts vs Completed Exams)"
            )
            fig_cov.update_layout(xaxis_tickangle=-40)
            st.plotly_chart(fig_cov, use_container_width=True)

            st.write("Subject Inventory Database Breakdown")
            st.dataframe(df_curriculum, use_container_width=True)
        else:
            st.info("No subject curriculum records match the selected filters.")

    with tab2:
        st.subheader("Active Student Assessment Roster")
        if not df_roster.empty:
            fig_roster = px.bar(
                df_roster,
                x="full_name",
                y=["exams_completed", "quizzes_taken"],
                title="Submissions by Learner: Full Exam Attempts vs. Quizzes",
                labels={"value": "Assessments Completed", "full_name": "Student Name"},
                barmode="stack"
            )
            fig_roster.update_layout(xaxis_tickangle=-30)
            st.plotly_chart(fig_roster, use_container_width=True)

            st.write("Student Records & Performance Metrics")
            st.dataframe(
                df_roster[[
                    "student_id", "full_name", "grade", "school_id",
                    "exams_completed", "avg_exam_percentage",
                    "quizzes_taken", "avg_quiz_score",
                    "blank_exam_responses", "total_exam_marks", "current_points"
                ]],
                use_container_width=True
            )
        else:
            st.info("No active student submissions found.")

    with tab3:
        st.subheader("Past Papers Exam Performance & Response Log")
        if not df_papers.empty:
            fig_papers = px.bar(
                df_papers.head(15),
                x="paper_title",
                y="total_exam_completions",
                color="avg_percentage_score",
                text="total_exam_completions",
                color_continuous_scale="Teal",
                labels={
                    "paper_title": "Exam Paper",
                    "total_exam_completions": "Exams Completed",
                    "avg_percentage_score": "Average Score (%)"
                },
                title="Exam Papers with Recorded Student Completions"
            )
            fig_papers.update_layout(xaxis_tickangle=-25)
            st.plotly_chart(fig_papers, use_container_width=True)

            st.write("Past Papers Catalog & Performance Ledger")
            st.dataframe(df_papers, use_container_width=True)
        else:
            st.info("No past papers found matching the filters.")

    with tab4:
        st.subheader("Student Exam Pacing & Time Spent Analytics")
        if not df_pacing.empty:
            avg_exam_mins = df_pacing["time_taken_minutes"].mean()
            avg_sec_per_q = df_pacing["avg_seconds_per_question"].dropna().mean()
            fastest_exam  = df_pacing["time_taken_minutes"].min()
            slowest_exam  = df_pacing["time_taken_minutes"].max()

            t1, t2, t3, t4 = st.columns(4)
            t1.metric("Avg Exam Completion Time", f"{avg_exam_mins:.1f} mins")
            t2.metric("Avg Pace per Question", f"{avg_sec_per_q:.1f} sec/q" if pd.notnull(avg_sec_per_q) else "N/A")
            t3.metric("Fastest Attempt", f"{fastest_exam:.1f} mins")
            t4.metric("Longest Attempt", f"{slowest_exam:.1f} mins")

            st.markdown("#### Pacing vs. Performance: Does Rushing Lead to Lower Scores?")
            fig_scatter = px.scatter(
                df_pacing,
                x="avg_seconds_per_question",
                y="score_percentage",
                size="total_questions_attempted",
                color="subject_name",
                hover_name="student_name",
                hover_data=["paper_title", "time_taken_minutes", "score"],
                labels={
                    "avg_seconds_per_question": "Average Time per Question (seconds)",
                    "score_percentage": "Exam Score (%)",
                    "subject_name": "Subject"
                },
                title="Response Pace vs. Examination Score (%)"
            )
            st.plotly_chart(fig_scatter, use_container_width=True)

            st.markdown("#### Average Answering Pace by Subject")
            subj_pacing = df_pacing.groupby("subject_name")["avg_seconds_per_question"].mean().reset_index()
            fig_subj_pacing = px.bar(
                subj_pacing,
                x="subject_name",
                y="avg_seconds_per_question",
                text="avg_seconds_per_question",
                labels={
                    "subject_name": "Subject",
                    "avg_seconds_per_question": "Avg Seconds / Question"
                },
                title="Average Time Invested per Question Across Subjects"
            )
            fig_subj_pacing.update_traces(texttemplate='%{text:.1f}s', textposition='outside')
            st.plotly_chart(fig_subj_pacing, use_container_width=True)

            st.markdown("#### Detailed Student Time Ledger")
            display_pacing_cols = [
                "student_name", "subject_name", "paper_title",
                "allocated_duration_mins", "time_taken_minutes",
                "total_questions_attempted", "avg_seconds_per_question",
                "score", "total_marks", "score_percentage", "completed_at"
            ]
            st.dataframe(df_pacing[display_pacing_cols], use_container_width=True)
        else:
            st.info("No completed exam sessions logged with start/end time data yet.")

    with tab5:
        st.subheader("Daily Assessment Activity (Past 30 Days)")
        if not df_activity.empty:
            fig_line = px.line(
                df_activity,
                x="activity_date",
                y=["total_quizzes", "total_exams"],
                markers=True,
                labels={"activity_date": "Date", "value": "Completed Submissions"},
                title="Daily Activity Volume: Quizzes vs. NSC Exams"
            )
            st.plotly_chart(fig_line, use_container_width=True)
            st.dataframe(df_activity, use_container_width=True)
        else:
            st.info("No submissions logged in the past 30 days.")

    with tab6:
        st.subheader("Student Acquisition & Daily Registration Rates")
        if not df_onboarding.empty:
            df_onboarding["created_at"] = pd.to_datetime(df_onboarding["created_at"])
            df_onboarding["registration_date"] = pd.to_datetime(df_onboarding["registration_date"]).dt.date

            today = pd.Timestamp.now().date()
            seven_days_ago = today - pd.Timedelta(days=7)
            thirty_days_ago = today - pd.Timedelta(days=30)

            joined_today   = (df_onboarding["registration_date"] == today).sum()
            joined_last_7  = (df_onboarding["registration_date"] >= seven_days_ago).sum()
            joined_last_30 = (df_onboarding["registration_date"] >= thirty_days_ago).sum()

            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Total Cohort Size", f"{len(df_onboarding):,}")
            m2.metric("Joined Today", f"{joined_today:,}")
            m3.metric("Joined Last 7 Days", f"{joined_last_7:,}")
            m4.metric("Joined Last 30 Days", f"{joined_last_30:,}")

            df_daily_signups = (
                df_onboarding.groupby("registration_date")
                .size()
                .reset_index(name="new_signups")
                .sort_values("registration_date")
            )

            days_range = st.radio(
                "Trend Horizon",
                options=[14, 30, 60, 90, 0],
                format_func=lambda x: "All Time" if x == 0 else f"Past {x} Days",
                horizontal=True
            )

            plot_data = df_daily_signups if days_range == 0 else df_daily_signups.tail(days_range)

            fig_daily_growth = px.bar(
                plot_data,
                x="registration_date",
                y="new_signups",
                text="new_signups",
                labels={
                    "registration_date": "Date",
                    "new_signups": "New Students Joined"
                },
                title="Daily Student Registration / Acquisition Volume"
            )
            fig_daily_growth.update_traces(textposition="outside")
            fig_daily_growth.update_layout(xaxis_tickangle=-30, yaxis_title="Number of Registrations")
            st.plotly_chart(fig_daily_growth, use_container_width=True)

            st.markdown("#### Student Cohort Register")
            display_cols = ["student_id", "full_name", "email", "grade", "school_id", "created_at", "last_seen", "is_active"]
            valid_cols = [c for c in display_cols if c in df_onboarding.columns]
            
            st.dataframe(
                df_onboarding[valid_cols],
                use_container_width=True
            )
        else:
            st.info("No student onboarding records found.")

except Exception as e:
    st.error(f"Database Query Error: {e}")
