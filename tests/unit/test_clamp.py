from app.services.text import clamp_filename, clamp_text


class TestClampText:
    def test_none_and_blank_become_none(self):
        assert clamp_text(None, 10) is None
        assert clamp_text("   ", 10) is None
        assert clamp_text("", 10) is None

    def test_strips_and_keeps_a_short_value(self):
        assert clamp_text("  Acme  ", 10) == "Acme"

    def test_cuts_to_the_column_length(self):
        assert clamp_text("S" * 300, 255) == "S" * 255

    def test_coerces_a_non_string(self):
        assert clamp_text(123456, 4) == "1234"


class TestClampFilename:
    def test_does_not_strip(self):
        assert clamp_filename("  invoice.pdf", 255) == "  invoice.pdf"

    def test_cuts_without_inventing_an_extension(self):
        name = "a" * 300 + ".png"
        assert clamp_filename(name, 255) == name[:255]

    def test_missing_name_has_a_fallback(self):
        assert clamp_filename(None, 255) == "upload"
        assert clamp_filename("", 255) == "upload"
