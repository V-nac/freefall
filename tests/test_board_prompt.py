from freefall.brain.board_prompt import MAX_SKILL_FILE_CHARS, MAX_SKILL_TOTAL_CHARS
from freefall.brain.prompt import GUIDE_PROMPT, system_prompt


def test_default_guide_prompt_unchanged(monkeypatch):
    monkeypatch.delenv("FREEFALL_GUIDE_PROMPT", raising=False)
    assert system_prompt(guide=True, platform="macos") == GUIDE_PROMPT


def test_board_prompt_only_in_guide_with_draw(monkeypatch):
    monkeypatch.setenv("FREEFALL_GUIDE_PROMPT", "board")
    monkeypatch.delenv("FREEFALL_SKILL_DIR", raising=False)
    assert "brainstorming whiteboard" in system_prompt(guide=True)
    assert "brainstorming whiteboard" not in system_prompt(guide=False)
    assert "brainstorming whiteboard" not in system_prompt(guide=True, draw=False)


def test_board_prompt_appends_skills_with_caps(monkeypatch, tmp_path):
    (tmp_path / "a.md").write_text("alpha rule")
    (tmp_path / "skills").mkdir()
    (tmp_path / "skills" / "other.md").write_text("another tool's file format")
    (tmp_path / "b.md").write_text("b" * (MAX_SKILL_FILE_CHARS + 500))
    (tmp_path / "skip.txt").write_text("not markdown")
    for i in range(10):
        (tmp_path / f"z{i}.md").write_text("z" * MAX_SKILL_FILE_CHARS)
    monkeypatch.setenv("FREEFALL_GUIDE_PROMPT", "board")
    monkeypatch.setenv("FREEFALL_SKILL_DIR", str(tmp_path))
    text = system_prompt(guide=True)
    assert "alpha rule" in text and "not markdown" not in text
    assert "another tool" not in text
    assert "b" * MAX_SKILL_FILE_CHARS in text and "b" * (MAX_SKILL_FILE_CHARS + 1) not in text
    assert text.count("z" * 1000) * 1000 <= MAX_SKILL_TOTAL_CHARS


def test_missing_skill_dir_is_ignored(monkeypatch, tmp_path):
    monkeypatch.setenv("FREEFALL_GUIDE_PROMPT", "board")
    monkeypatch.setenv("FREEFALL_SKILL_DIR", str(tmp_path / "nope"))
    assert "Board skills" not in system_prompt(guide=True)
