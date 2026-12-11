"""The LinkedIn drafts and images stay on the author's disk, never in the repository."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def test_no_linkedin_file_is_tracked_by_git():
    assert _git("ls-files", "docs/linkedin").strip() == ""


def test_linkedin_folder_is_ignored_by_git():
    ignored = subprocess.run(["git", "check-ignore", "-q", "docs/linkedin/series.md"], cwd=ROOT)
    assert ignored.returncode == 0


def test_readme_images_exist_and_do_not_live_in_the_linkedin_folder():
    readme = (ROOT / "README.md").read_text()
    sources = re.findall(r'<img src="([^"]+)"', readme)
    assert sources, "the README shows screenshots"
    for src in sources:
        assert "linkedin" not in src
        assert (ROOT / src).is_file(), src
        assert _git("ls-files", src).strip() == src


def test_docs_that_mention_the_linkedin_folder_say_it_is_local_only():
    for name in ("README.md", "specs/plan.md"):
        for line in (ROOT / name).read_text().splitlines():
            if "linkedin/" in line:
                assert "local" in line.lower(), (name, line)
