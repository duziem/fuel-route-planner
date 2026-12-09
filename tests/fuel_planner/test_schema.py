from pathlib import Path

from django.core.management import call_command


def test_schema_generation_emits_no_warnings(tmp_path: Path) -> None:
    call_command("spectacular", "--fail-on-warn", "--validate", "--file", str(tmp_path / "s.yml"))
