import pytest

from updraft.actions import Action
from updraft.instant import instant, is_everyday
from updraft.names import choose_program, folder, matching, web_address
from updraft.reader import Element, Page, lay_out
from updraft.safety import Gate

EMPTY = Page("x")


@pytest.mark.parametrize("said,keys", [
    ("Undo that.", "ctrl+z"), ("Can you save it please", "ctrl+s"), ("Copy", "ctrl+c"), ("New tab", "ctrl+t"), ("Go back", "alt+left"),
    ("Turn up the volume", "volume_up*5"), ("Mute the sound", "volume_mute"), ("Pause the music", "media_play_pause"),
    ("Show the desktop", "win+d"), ("Press enter", "enter"), ("Press control S", "ctrl+s"), ("hit the escape key", "esc"),
    ("Press control shift T", "ctrl+shift+t"), ("press Ctrl+Alt+Delete", "ctrl+alt+delete"), ("Press down three times", "down*3"),
    ("press F5", "f5"), ("press alt F4", "alt+f4"), ("Press control plus A", "ctrl+a"), ("go to the top of the page", "ctrl+home"),
    ("scroll to the bottom", "ctrl+end"), ("scroll all the way down to the bottom", "ctrl+end"), ("press page down", "page_down")])
def test_shortcuts(said, keys):
    assert instant(said, EMPTY)[0] == [{"a": "key", "keys": keys}]


@pytest.mark.parametrize("said,dy", [("Scroll down", 8), ("scroll up a bit", -3), ("Scroll down a lot", 20), ("scroll", 8), ("Scroll up", -8)])
def test_scroll(said, dy):
    assert instant(said, EMPTY)[0] == [{"a": "scroll", "dy": dy}]


@pytest.mark.parametrize("said,url", [
    ("Google cheap flights to Rome", "https://www.google.com/search?q=cheap+flights+to+Rome"),
    ("search the web for how to tie a tie", "https://www.google.com/search?q=how+to+tie+a+tie"),
    ("Search YouTube for jazz piano", "https://www.youtube.com/results?search_query=jazz+piano"),
    ("play lofi beats on YouTube", "https://www.youtube.com/results?search_query=lofi+beats")])
def test_searches(said, url):
    assert instant(said, EMPTY)[0] == [{"a": "open", "name": url}]


@pytest.mark.parametrize("said", [
    "Save it as shopping list", "press Save", "undo the last three changes", "copy the first paragraph", "search for invoice",
    "type hello in Notepad", "go to my downloads", "make the font bigger", "turn it off", "print two copies", "open google maps",
    "close Notepad", "press the red button", "scroll to the comments", "find my flight", "play Paper Boats"])
def test_leaves_the_rest_to_the_model(said):
    assert instant(said, EMPTY) is None


def test_typing():
    page = lay_out("x", [Element("edit", "To", (0, 0, 90, 20)), Element("edit", "Body", (0, 40, 90, 300), "Hi", "focused")])
    assert instant("Type hello, how are you?", page)[0] == [{"a": "type", "text": "hello, how are you?", "at": "Body"}]
    assert instant("type yes and press enter", page)[0][0]["text"] == "yes\n"
    one = lay_out("x", [Element("edit", "Search", (0, 0, 90, 20))])
    assert instant("type cats", one)[0] == [{"a": "type", "in": "Search", "text": "cats"}]
    two = lay_out("x", [Element("edit", "A", (0, 0, 90, 20)), Element("edit", "B", (0, 40, 90, 60))])
    assert instant("type cats", two) is None


def test_which_window():
    titles = [(1, "Daily Crossword - Firefox"), (2, "Letter to Sam - Word"), (3, "How to use Notepad - Google Chrome"), (4, "*notes - Notepad")]
    assert matching("word", titles) == 2 and matching("notepad", titles) == 4 and matching("the Chrome browser", titles) == 3
    assert matching("letter to sam", titles) == 2 and matching("paint", titles) == 0 and matching("cross", titles) == 0


def test_which_program():
    have = dict.fromkeys(("Word", "WordPad", "Notepad", "Notepad++", "Google Chrome", "Calculator", "Uninstall Zoom", "Zoom Workplace", "Paint", "VLC media player"), "id")
    for said, want in (("word", "Word"), ("note pad", "Notepad"), ("chrome", "Google Chrome"), ("the calculator app", "Calculator"), ("calculater", "Calculator"),
                       ("zoom", "Zoom Workplace"), ("VLC", "VLC media player"), ("paint the fence", ""), ("photoshop", ""), ("", "")):
        assert choose_program(said, have) == want, said


def test_places():
    assert folder("my downloads") and folder("Documents folder") and folder("the recycle bin") and not folder("invoices")
    assert web_address("YouTube") == "https://youtube.com" and web_address("example.com") == "https://example.com"
    assert not web_address("setup.exe") and not web_address("report.pdf") and not web_address("notepad") and not web_address("javascript:alert(1)")


@pytest.mark.parametrize("role,label,asks", [
    ("button", "Send", True), ("button", "Delete", True), ("menuitem", "Delete", True), ("link", "Buy now", True), ("button", "Allow", True),
    ("menuitem", "Format", False), ("listitem", "order form.docx", False), ("tab", "Your order", False), ("menuitem", "Replace...", False),
    ("treeitem", "Sent", False), ("listitem", "Delete", True), ("listitem", "Send now", True),
    ("listitem", "Delete permanently", True), ("tab", "Buy", True), ("button", "Replace all", True)])
def test_only_asks_when_it_matters(role, label, asks):
    assert bool(Gate().review(Action("click", {"on": label, "role": role}))) is asks


def test_long_pages_are_kept_short():
    article = [Element("text", f"Sentence number {i} of a very long article about nothing much.", (0, i * 20, 600, i * 20 + 15)) for i in range(900)]
    page = lay_out("Article", [*article, Element("button", "Subscribe", (0, 30000, 90, 30020))])
    assert len(page.text) < 4000 and "Subscribe" in page.items


def test_overheard():
    assert all(map(is_everyday, ("Volume up", "louder", "next song", "Undo that", "go back please")))
    assert not any(map(is_everyday, ("back", "skip", "I went back", "forward", "play")))
