import pytest

from updraft.spoken import correction, steps


@pytest.mark.parametrize("said,want", [
    ("Open Notepad and type hello", ["Open Notepad", "type hello"]),
    ("Open Calculator, press seven, then press plus", ["Open Calculator", "press seven", "press plus"]),
    ("Go to example.com and then scroll down", ["Go to example.com", "scroll down"]),
    ("Open Notepad. Type hello, how are you?", ["Open Notepad", "Type hello, how are you?"]),
    ("Click File and choose Save", ["Click File", "choose Save"]),
    ("Archive the email from Tom and Ana", ["Archive the email from Tom and Ana"]),
    ("Type bread and open the door", ["Type bread and open the door"]),
    ("Type bread and milk, then press enter", ["Type bread and milk", "press enter"]),
    ("Search for rock and play music", ["Search for rock and play music"]),
    ("Tell Sam I will go and see him", ["Tell Sam I will go and see him"]),
    ("Open Notepad and", ["Open Notepad and"]),
    ("Then press eight, then press equals", ["press eight", "press equals"]), ("And then open Paint", ["open Paint"]),
    ("And that was it", ["And that was it"]),
    ("Make the font bigger", ["Make the font bigger"])])
def test_steps(said, want):
    assert steps(said) == want


@pytest.mark.parametrize("said,want", [
    ("No, open Calculator instead.", "open Calculator"), ("Actually, close it", "close it"),
    ("Wait, no, press cancel", "press cancel"), ("No, the other one", ""), ("Open Notepad", ""), ("No", "")])
def test_correction(said, want):
    assert correction(said) == want
