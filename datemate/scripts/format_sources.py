"""Format (and with --check, verify) Python and JavaScript sources; --check is used in CI.

Python: ruff format plus ruff lint (pyflakes rules, see pyproject.toml) on the paths below.
JavaScript: jsbeautifier on the listed files. Expand JAVASCRIPT when migrating another legacy file.
Vendor files are excluded.
"""

import subprocess
import sys
from pathlib import Path

import jsbeautifier

ROOT = Path(__file__).resolve().parents[1]
# All application and script code is formatted. Tests are not yet: many keep long inline
# browser scripts, and pytest fixtures imported by name look like unused imports to linters.
PYTHON = [
    "app",
    "scripts",
    "tests/test_architecture.py",
]
JAVASCRIPT = [
    "app.js",
    "place-dialog.js",
    "plan-actions.js",
    "leisure.js",
    "experience.js",
    "price-controls.js",
    "plan-detail.js",
    "reviews.js",
    "execution-summary.js",
    "planning-outcomes.js",
    "feedback.js",
    "feedback-admin.js",
    "popups.js",
    "parking.js",
    "review-facts.js",
    "delay-check.js",
    "day-of.js",
    "action-card.js",
]


def main():
    check = "--check" in sys.argv
    result = subprocess.run(
        [sys.executable, "-m", "ruff", "format", *(["--check"] if check else []), *PYTHON],
        cwd=ROOT,
        check=False,
    )
    failed = result.returncode != 0
    lint = subprocess.run(
        [sys.executable, "-m", "ruff", "check", *([] if check else ["--fix"]), *PYTHON, "tests"],
        cwd=ROOT,
        check=False,
    )
    failed = failed or lint.returncode != 0
    options = jsbeautifier.default_options()
    options.indent_size = 2
    for name in JAVASCRIPT:
        path = ROOT / "static" / name
        source = path.read_text(encoding="utf-8")
        formatted = jsbeautifier.beautify(source, options) + "\n"
        if source != formatted:
            if check:
                print(f"Needs formatting: static/{name}")
                failed = True
            else:
                path.write_text(formatted, encoding="utf-8")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
