from updraft.prompt_text import grammar
from updraft.reader import Element as E
from updraft.reader import find, lay_out


def inbox():
    out = [E("edit", "Search", (20, 10, 300, 34)), E("button", "Compose", (320, 10, 400, 34))]
    for i, who in enumerate(("Priya", "Tom")):
        y = 60 + i * 40
        out += [E("text", who, (20, y, 80, y + 20)), E("text", "Hello", (100, y, 200, y + 20)),
                E("button", "Delete", (400, y, 460, y + 20))]
    return out


def test_layout_reads_in_rows_and_tells_repeats_apart():
    page = lay_out("Mail", inbox(), ["Notepad"])
    assert page.text.splitlines() == [
        "Window: Mail", 'edit "Search" (empty)  button "Compose"',
        'Priya  Hello  |  button "Delete for Priya"', 'Tom  Hello  |  button "Delete for Tom"',
        "Other open windows: Notepad"]
    assert page.items["Delete for Tom"].box[1] == 100


def test_labels_are_always_unique_and_safe():
    page = lay_out("x", [E("button", 'Say "hi"\\', (0, i * 40, 50, i * 40 + 20)) for i in range(3)])
    assert list(page.items) == ["Say 'hi'/", "Say 'hi'/ (2)", "Say 'hi'/ (3)"]


def test_find_only_when_certain():
    page = lay_out("Mail", inbox())
    assert find(page, "compose") == "Compose" and find(page, "delete") is None and find(page, "") is None


def test_grammar_offers_only_what_is_there():
    g = grammar(lay_out("Mail", inbox()))
    assert '"\\"Delete for Tom\\""' in g and 'box ::= "\\"Search\\""' in g
    empty = grammar(lay_out("Game", []))
    assert "click" not in empty and '\\"in\\"' not in empty


def test_very_long_windows_are_cut():
    page = lay_out("x", [E("button", f"b{i}", (0, i * 30, 50, i * 30 + 20)) for i in range(500)])
    assert len(page.items) == 160
