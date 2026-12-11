"""After the GitHub repo was renamed to `expenseai`, public links must use the new name."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OLD = "AI_agent_expense_tracker"
NEW = "KavishBhatia/expenseai"


def _tracked_text_files():
    names = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True,
                           check=True).stdout.split("\0")
    for name in filter(None, names):
        if name.startswith("docs/archive/") or name == "tests/test_repo_name_links.py":
            continue
        path = ROOT / name
        if path.suffix in {".md", ".yml", ".yaml", ".toml", ".sh", ".py", ".json", ".txt"} and path.is_file():
            yield name, path.read_text(errors="ignore")


def test_no_github_url_uses_the_old_repository_name():
    for name, text in _tracked_text_files():
        assert f"github.com/KavishBhatia/{OLD}" not in text, name
        assert f"github.com/kavishbhatia/{OLD}" not in text, name
        assert f"KavishBhatia/{OLD}/" not in text, name


def test_readme_badge_and_clone_use_the_new_name():
    readme = (ROOT / "README.md").read_text()
    assert f"actions/workflow/status/{NEW}/ci.yml" in readme
    assert f"git clone https://github.com/{NEW}.git" in readme
    assert "cd expenseai" in readme


def test_deploy_guide_clone_uses_the_new_name_and_explains_the_server_folder():
    guide = (ROOT / "docs" / "deploy-oracle.md").read_text()
    assert f"git clone https://github.com/{NEW}.git" in guide
    assert "server folder" in guide.lower()
