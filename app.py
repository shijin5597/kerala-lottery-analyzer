"""Streamlit entry point for the Kerala lottery analyzer."""

import streamlit as st

st.set_page_config(page_title="Kerala Lottery Analyzer", page_icon="🎟️", layout="wide")

page = st.navigation(
    [
        st.Page(
            "app_pages/dashboard.py",
            title="Results analyzer",
            icon=":material/analytics:",
            default=True,
        ),
        st.Page(
            "app_pages/first_prize_predictions.py",
            title="First-prize picks",
            icon=":material/looks_3:",
        ),
    ],
    position="top",
)
page.run()
