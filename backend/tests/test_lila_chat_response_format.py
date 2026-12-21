"""Unit tests for matches_response_format in chat_lessons."""

import pytest

from galaxy_backend.lila_core.chat_lessons import matches_response_format, ResponseFormat


class TestMatchesResponseFormat:
    """Tests for the matches_response_format function."""

    # --- single_line ---

    def test_single_line_one_nonempty_line_passes(self):
        """A single non-empty line passes for single_line."""
        assert matches_response_format("Hello world", "single_line") is True

    def test_single_line_one_nonempty_line_with_surrounding_whitespace_passes(self):
        """One non-empty line with blank lines around it passes (they are stripped)."""
        assert matches_response_format("  \n  Hello world  \n  ", "single_line") is True
        assert matches_response_format("\n\nText\n\n", "single_line") is True
        assert matches_response_format("\t  \nContent\n  \t", "single_line") is True

    def test_single_line_empty_string_fails(self):
        """Empty string fails for single_line."""
        assert matches_response_format("", "single_line") is False

    def test_single_line_only_whitespace_fails(self):
        """String with only whitespace/newlines fails for single_line."""
        assert matches_response_format("   \n\t\n  ", "single_line") is False

    def test_single_line_two_nonempty_lines_fails(self):
        """Two non-empty lines fail for single_line."""
        assert matches_response_format("Line one\nLine two", "single_line") is False

    def test_single_line_multiple_nonempty_lines_fails(self):
        """Three or more non-empty lines fail for single_line."""
        assert matches_response_format("One\nTwo\nThree", "single_line") is False

    def test_single_line_line_with_only_spaces_between_content_fails(self):
        """A line with internal spaces is still one line; two such lines fail."""
        assert matches_response_format("First line\nSecond line", "single_line") is False

    # --- bullet_list ---

    def test_bullet_list_two_items_with_dash_passes(self):
        """Two bullet points with '- ' prefix pass for bullet_list."""
        assert matches_response_format("- First\n- Second", "bullet_list") is True

    def test_bullet_list_two_items_with_asterisk_passes(self):
        """Two bullet points with '* ' prefix pass for bullet_list."""
        assert matches_response_format("* First\n* Second", "bullet_list") is True

    def test_bullet_list_mixed_markers_passes(self):
        """Mixed '- ' and '* ' markers pass for bullet_list."""
        assert matches_response_format("- First\n* Second", "bullet_list") is True
        assert matches_response_format("* First\n- Second", "bullet_list") is True
        assert matches_response_format("- One\n* Two\n- Three", "bullet_list") is True

    def test_bullet_list_three_or_more_items_passes(self):
        """Three or more bullet points pass for bullet_list."""
        assert matches_response_format("- A\n- B\n- C", "bullet_list") is True
        assert matches_response_format("* A\n* B\n* C\n* D", "bullet_list") is True

    def test_bullet_list_with_surrounding_whitespace_passes(self):
        """Bullet list with blank lines around passes (they are stripped)."""
        assert matches_response_format("  \n- First\n- Second\n  ", "bullet_list") is True
        assert matches_response_format("\n\n* Item\n* Item\n\n", "bullet_list") is True

    def test_bullet_list_one_item_fails(self):
        """A single bullet point fails for bullet_list (requires >= 2)."""
        assert matches_response_format("- Only one", "bullet_list") is False
        assert matches_response_format("* Only one", "bullet_list") is False

    def test_bullet_list_empty_string_fails(self):
        """Empty string fails for bullet_list."""
        assert matches_response_format("", "bullet_list") is False

    def test_bullet_list_only_whitespace_fails(self):
        """String with only whitespace fails for bullet_list."""
        assert matches_response_format("   \n  \n", "bullet_list") is False

    def test_bullet_list_one_valid_one_invalid_fails(self):
        """One valid bullet and one non-bullet line fails."""
        assert matches_response_format("- Valid\nNot a bullet", "bullet_list") is False
        assert matches_response_format("Not a bullet\n- Valid", "bullet_list") is False
        assert matches_response_format("- Valid\n  Not a bullet", "bullet_list") is False

    def test_bullet_list_missing_space_after_marker_fails(self):
        """Bullet markers without space after dash/asterisk fail."""
        assert matches_response_format("-No space\n- Second", "bullet_list") is False
        assert matches_response_format("*No space\n* Second", "bullet_list") is False

    def test_bullet_list_other_marker_fails(self):
        """Other list markers (e.g., '+ ', '1. ') fail."""
        assert matches_response_format("+ First\n+ Second", "bullet_list") is False
        assert matches_response_format("1. First\n2. Second", "bullet_list") is False
        assert matches_response_format("• First\n• Second", "bullet_list") is False

    def test_bullet_list_tab_instead_of_space_fails(self):
        """Tab after marker fails (requires space)."""
        assert matches_response_format("-\tFirst\n-\tSecond", "bullet_list") is False

    # --- edge cases ---

    def test_lines_stripped_before_check(self):
        """Leading/trailing whitespace on each line is stripped before checking."""
        assert matches_response_format("  - First  \n  - Second  ", "bullet_list") is True
        assert matches_response_format("  Single  ", "single_line") is True

    def test_internal_empty_lines_removed(self):
        """Empty lines between content are removed, not counted."""
        assert matches_response_format("- First\n\n- Second", "bullet_list") is True
        assert matches_response_format("First\n\n", "single_line") is True


if __name__ == "__main__":
    pytest.main([__file__, "-v"])