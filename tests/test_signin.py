"""Clinician sign-in (R5, R7): one demo password, real bcrypt/JWT on the API, and only a salted hash in the browser.

The dashboard's offline demo mode verifies passwords with dashboard/src/auth.js; these tests check it agrees with the
Python hash written by ``python -m app.make_env``, and that the plain password never lands in the dashboard build inputs.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from app import make_env

ROOT = Path(__file__).resolve().parents[1]


def test_make_env_writes_secrets_and_only_a_hash_for_the_browser(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(make_env, "ROOT", tmp_path)
    assert make_env.main(["--password", "test-only-demo-pass"]) == 0
    env = dict(line.split("=", 1) for line in (tmp_path / ".env").read_text().splitlines() if "=" in line and not line.startswith("#"))
    assert env["SV_DEMO_PASSWORD"] == "test-only-demo-pass" and len(env["SV_SECRET_KEY"]) >= 48
    browser = {k: v for k, v in env.items() if k.startswith("VITE_")}            # what Vite may expose to the page
    assert "test-only-demo-pass" not in json.dumps(browser)
    assert make_env.verify_demo_auth(browser["VITE_SV_DEMO_AUTH"], "test-only-demo-pass")
    assert not make_env.verify_demo_auth(browser["VITE_SV_DEMO_AUTH"], "wrong-password")
    assert "$" not in browser["VITE_SV_DEMO_AUTH"]                                  # safe for docker compose / dotenv expansion
    assert make_env.main(["--password", "x"]) == 1                                  # refuses to overwrite …
    assert make_env.main(["--force", "--password", "short"]) == 1                   # … and refuses weak passwords


def test_no_demo_password_or_hash_in_source():
    real_hash = re.compile(r"pbkdf2-sha256:\d+:[0-9a-f]{32}:[0-9a-f]{64}")
    files = [p for p in ROOT.rglob("*") if p.is_file() and p.suffix in {".js", ".jsx", ".py", ".json", ".md", ".yml", ".html"}
             and not {"node_modules", "dist", "dist-single"} & set(p.parts)]
    assert not [str(p.relative_to(ROOT)) for p in files if real_hash.search(p.read_text(errors="ignore"))], "the demo hash belongs in .env, not in source"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js not installed")
def test_browser_check_matches_python_hash(tmp_path):
    spec = make_env.demo_auth_hash("test-only-demo-pass", iterations=2000)
    script = f"""
import {{ verifyDemoPassword, createLoginGuard }} from '{(ROOT / "dashboard" / "src" / "auth.js").as_uri()}';
const spec = {json.dumps(spec)};
const g = createLoginGuard(5, 60000);
for (let i = 0; i < 5; i += 1) g.fail('u', 1000);
console.log(JSON.stringify({{ ok: await verifyDemoPassword(spec, 'test-only-demo-pass'), bad: await verifyDemoPassword(spec, 'nope'),
  empty: await verifyDemoPassword('', 'x'), locked: g.locked('u', 2000), later: g.locked('u', 70000) }}));
"""
    (tmp_path / "t.mjs").write_text(script)
    res = subprocess.run(["node", str(tmp_path / "t.mjs")], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout) == {"ok": True, "bad": False, "empty": False, "locked": True, "later": False}


def test_passphrase_with_a_space_round_trips_through_env(tmp_path, monkeypatch):
    """Passphrases with a space (like the one used for the demo) must survive .env quoting."""
    from dotenv import dotenv_values
    monkeypatch.setattr(make_env, "ROOT", tmp_path)
    assert make_env.main(["--password", "test pass 9876"]) == 0
    env = dotenv_values(tmp_path / ".env")
    assert env["SV_DEMO_PASSWORD"] == "test pass 9876"
    assert make_env.verify_demo_auth(env["VITE_SV_DEMO_AUTH"], "test pass 9876")


def test_seed_renames_accounts_and_follows_a_new_password(tmp_path):
    """An existing database (e.g. the Docker volume) picks up the renamed account and a changed SV_DEMO_PASSWORD."""
    from app.db import Clinician, make_engine, make_session_factory
    from app.security import verify_password
    from app.seed import seed
    Session = make_session_factory(make_engine(f"sqlite:///{tmp_path / 'seed.db'}"))
    seed(Session, "old-password-1")
    with Session() as db:                                    # simulate a database created before the rename
        db.get(Clinician, "CLN-101").username = "aisha.rahman"
        db.commit()
    seed(Session, "test pass 9876")
    with Session() as db:
        c = db.get(Clinician, "CLN-101")
        assert (c.username, c.name) == ("tonim", "Dr Tonim")
        assert verify_password("test pass 9876", c.password_hash) and not verify_password("old-password-1", c.password_hash)
