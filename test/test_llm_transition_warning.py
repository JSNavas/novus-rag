"""The fallback warning is one line per transition, not one per file."""
import llm


def test_transition_warning_is_printed_once(capsys):
    llm._warned_transitions.clear()
    llm._warn_transition("opencode:hy4-flash#2", "opencode:hy4-flash#3")
    llm._warn_transition("opencode:hy4-flash#2", "opencode:hy4-flash#3")
    text = capsys.readouterr().err
    assert text.count("not available in time") == 1
    assert "opencode:hy4-flash#account-2" in text
    assert "opencode:hy4-flash#account-3" in text


def test_a_new_transition_is_still_reported(capsys):
    llm._warned_transitions.clear()
    llm._warn_transition("opencode:hy4-flash#1", "opencode:hy4-flash#2")
    llm._warn_transition("opencode:hy4-flash#2", "opencode:hy4-flash#3")
    assert capsys.readouterr().err.count("not available in time") == 2
