"""Start the studio. Viewers pick a theme from the top bar; STUDIO_THEME (capgemini, midnight, private, graphite) sets the default.
Usage: python launch.py [extra streamlit flags, e.g. --server.port 8501]"""
import os
import sys

from streamlit.web import cli

os.chdir(os.path.dirname(os.path.abspath(__file__)))
sys.argv = ['streamlit', 'run', 'app.py', *sys.argv[1:]]
sys.exit(cli.main())
