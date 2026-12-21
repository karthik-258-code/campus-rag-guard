import re
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "static"
SCRIPTS = sorted(STATIC.glob("*.js"))


def index_html() -> str:
    return (STATIC / "index.html").read_text(encoding="utf-8")


# Each of these turns a string into live HTML. The model's reply can be
# attacker-controlled, so none of them may appear in any of our scripts.
@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
@pytest.mark.parametrize("dangerous", ["innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("])
def test_scripts_never_turn_text_into_html(script, dangerous):
    assert dangerous not in script.read_text(encoding="utf-8")


def test_index_loads_app_js():
    assert re.search(r'<script[^>]+src="/static/app\.js"', index_html())


def test_question_box_limits_length_like_the_server():
    assert re.search(r'<textarea[^>]+maxlength="1000"', index_html())


def test_page_has_no_inline_event_handlers():
    # onclick="..." in HTML is the same pattern XSS payloads use; keep all code in .js files.
    assert not re.search(r"\son[a-z]+\s*=", index_html())


def test_theme_is_set_before_the_page_paints():
    html = index_html()
    head = html[: html.index("</head>")]
    assert '<script src="/static/theme.js"></script>' in head  # in <head>, not deferred: no white flash


def test_theme_toggle_exists_and_dark_variant_is_class_based():
    html = index_html()
    assert re.search(r'<button[^>]+id="theme-toggle"[^>]+aria-label="[^"]+"', html)
    assert "@custom-variant dark" in html


def test_theme_script_defaults_to_dark_and_remembers_the_choice():
    theme = (STATIC / "theme.js").read_text(encoding="utf-8")
    assert "localStorage" in theme and '"dark"' in theme
