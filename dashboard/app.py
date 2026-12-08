"""The Streamlit dashboard was replaced by the web portal (web/ + autoapply/web.py).

Start AutoApply with start.bat, or:  .venv\\Scripts\\python -m autoapply web   ->  http://localhost:8600
"""
import streamlit as st

st.title("AutoApply moved")
st.write("This old dashboard is retired. Close this window and double-click **start.bat**. "
         "The new portal opens at http://localhost:8600")
