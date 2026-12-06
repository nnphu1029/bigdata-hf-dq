"""Điểm vào Streamlit cho demo Vietnam Heart Failure Registry."""
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

import streamlit as st

import detection_tab
import gold_tab
import ingestion_tab

st.set_page_config(page_title="Vietnam Heart Failure Registry", layout="wide")


def render_demo():
    st.title("Vietnam Heart Failure Registry")
    reviewer = st.sidebar.text_input("Tên người duyệt", value="bacsi01")
    ingestion, detection, gold = st.tabs(
        ["Sinh và gửi dữ liệu", "Phát hiện và xử lý lỗi", "Kiểm tra và phát hành Gold"]
    )
    with ingestion:
        ingestion_tab.render()
    with detection:
        ready = detection_tab.render(reviewer)
    with gold:
        gold_tab.render(reviewer, ready)


st.navigation([
    st.Page(render_demo, title="Demo pipeline", default=True),
    st.Page("pages/5_Luat_kiem_tra.py", title="Luật kiểm tra"),
    st.Page("pages/6_Agent.py", title="Agent"),
]).run()
