"""Custom CSS overrides for the RBI regulatory assistant interface."""

import streamlit as st


def inject_styles() -> None:
    st.markdown(
        """
        <style>
        .stChatMessage {
            border-radius: 10px;
            padding: 0.6rem 0.75rem;
            margin-bottom: 0.5rem;
        }

        .stButton button {
            text-align: left;
            height: auto;
            white-space: normal;
            border-radius: 8px;
            border: 1px solid #d0d7de;
            background-color: #f6f8fa;
            color: #1f2328;
            font-size: 0.88rem;
            padding: 0.55rem 0.75rem;
        }
        .stButton button:hover {
            border-color: #1b4f72;
            background-color: #eaf2f8;
        }

        [data-testid="stMetricValue"] {
            font-size: 1.85rem;
            color: #1b4f72;
        }

        .stChatMessage .stMarkdown table {
            display: block;
            overflow-x: auto;
            max-width: 100%;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
