import re
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "static"


def app_js() -> str:
    return (STATIC / "app.js").read_text(encoding="utf-8")


def index_html() -> str:
    return (STATIC / "index.html").read_text(encoding="utf-8")


# Each of these turns a string into live HTML. The model's reply can be
# attacker-controlled, so none of them may appear in our script at all.
@pytest.mark.parametrize("dangerous", ["innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("])
def test_app_js_never_turns_text_into_html(dangerous):
    assert dangerous not in app_js()


def test_index_loads_app_js():
    assert re.search(r'<script[^>]+src="/static/app\.js"', index_html())


def test_question_box_limits_length_like_the_server():
    assert re.search(r'<textarea[^>]+maxlength="1000"', index_html())


def test_page_has_no_inline_event_handlers():
    # onclick="..." in HTML is the same pattern XSS payloads use; keep all code in app.js.
    assert not re.search(r"\son[a-z]+\s*=", index_html())
