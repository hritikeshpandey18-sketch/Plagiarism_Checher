"""Vercel entry point: the plagcheck web app as a serverless ASGI function.

On Vercel, scans run inside the request (no background jobs), with shorter internet-search
budgets, and data lives in /tmp, which is not kept between requests. Set BRAVE_API_KEY (or
GOOGLE_API_KEY + GOOGLE_CSE_ID), PLAGCHECK_CONTACT and OPENALEX_API_KEY as environment
variables in the Vercel project to configure search.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("PLAGCHECK_SERVERLESS", "1")

from plagcheck.web.app import create_app  # noqa: E402

app = create_app()
