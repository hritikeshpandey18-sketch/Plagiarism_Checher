"""Vercel mode: jobs finish inside the request; data goes to a temporary folder."""

import os
import subprocess
import sys
import textwrap


def test_serverless_entry_point_runs_checks_inside_the_request(tmp_path):
    script = textwrap.dedent("""
        import os, sys, json
        os.environ["PLAGCHECK_SERVERLESS"] = "1"
        sys.path.insert(0, "api")
        from fastapi.testclient import TestClient
        import index
        from plagcheck import websearch
        assert websearch.SERVERLESS and websearch.TOTAL_BUDGET == 60.0
        src = ("Coral reefs cover less than one percent of the ocean floor yet support about a "
               "quarter of all marine species, providing food and coastal protection.")
        with TestClient(index.app) as c:
            assert c.get("/api/status").json()["hosted"] is True
            job = c.post("/api/check", data={"text": "Intro. " + src, "use_library": "false"},
                         files=[("sources", ("reef.txt", src.encode(), "text/plain"))]).json()
            assert job["status"] == "done", job
            assert job["result"]["overall"] > 0.8
            assert "Plagiarism Checker" in c.get("/").text
        print("OK", index.app.state.plag.data)
    """)
    env = {**os.environ, "PLAGCHECK_HOME": str(tmp_path / "data")}
    r = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True,
                       timeout=300, env=env)
    assert r.returncode == 0, r.stderr[-2000:]
    assert "OK" in r.stdout and str(tmp_path) in r.stdout
