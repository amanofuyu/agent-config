"""用临时主目录和本地 Git 仓库验证安装、检查和移除。"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


class InstallScripts(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.repo = self.home / "agent-config"
        for folder in ("scripts", "global", "skills"):
            shutil.copytree(ROOT / folder, self.repo / folder, symlinks=True)

        self.upstream = self.home / "upstream"
        source = self.upstream / "examples/demo"
        (source / "agents").mkdir(parents=True)
        (source / "agents/openai.yaml").write_text("上游配置\n")
        (source / "SKILL.md").write_text("---\nname: demo\n---\n原版\n")
        self.env = dict(PATH=os.environ["PATH"], HOME=str(self.home), GIT_ALLOW_PROTOCOL="file")
        (self.home / ".gitconfig").write_text(
            f'[url "{self.upstream.as_uri()}"]\n    insteadOf = https://github.com/example/tools.git\n')
        self.git("init", "-q")
        self.git("add", ".")
        self.git("-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "-qm", "初版")
        self.profile = self.repo / "third-party/demo/openai.yaml"
        self.profile.parent.mkdir(parents=True)
        self.profile.write_text('interface:\n  display_name: "【手动】Demo"\npolicy:\n  allow_implicit_invocation: false\n')
        self.manifest = self.repo / "third-party/sources.json"
        self.manifest.write_text(json.dumps({"demo": {
            "repo": "example/tools", "path": "examples/demo", "commit": self.git("rev-parse", "HEAD")
        }}))
        self.vendor = self.repo / "vendor/demo"
        self.link = self.home / ".agents/skills/demo"

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.upstream, env=self.env, text=True).strip()

    def run_script(self, action, *names, fails=False):
        result = subprocess.run([self.repo / f"scripts/{action}.sh", *names], cwd=self.home,
                                env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, int(fails), result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return result.stderr

    def test_install_ignores_callers_git_worktree_and_index(self):
        original = self.upstream / "examples/demo/SKILL.md"
        original.write_text("未提交的修改\n")
        index = self.home / "caller-index"
        self.env.update(GIT_DIR=str(self.upstream / ".git"), GIT_WORK_TREE=str(self.upstream),
                        GIT_INDEX_FILE=str(index))
        self.run_script("install", "demo")
        self.assertEqual(original.read_text(), "未提交的修改\n")
        self.assertFalse(index.exists())
        self.assertIn("原版", (self.link / "SKILL.md").read_text())

    def test_hidden_directories_are_not_skills(self):
        (self.repo / "skills/.cache").mkdir()
        self.run_script("install")
        self.run_script("check")
        self.assertFalse((self.link.parent / ".cache").is_symlink())

    def test_install_all_uses_selected_commit_and_links_full_profile(self):
        (self.upstream / "examples/demo/SKILL.md").write_text("新版\n")
        self.git("-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "-qam", "新版")
        self.run_script("check", fails=True)
        self.assertFalse(self.vendor.exists())
        self.run_script("install")
        self.run_script("check")
        self.assertEqual(self.link.readlink(), self.vendor)
        self.assertIn("原版", (self.link / "SKILL.md").read_text())
        self.assertEqual((self.link / "agents/openai.yaml").readlink(), self.profile)
        self.assertEqual((self.home / ".codex/AGENTS.md").readlink(), self.repo / "global/AGENTS.md")
        self.assertEqual((self.link.parent / "retro").readlink(), self.repo / "skills/retro")

    def test_reinstall_repairs_missing_links_offline(self):
        self.run_script("install", "demo")
        self.assertFalse((self.home / ".codex").exists())
        self.upstream.rename(self.home / "offline")
        self.link.unlink()
        (self.vendor / "agents/openai.yaml").unlink()
        self.run_script("check", "demo", fails=True)
        self.assertFalse(self.link.is_symlink())
        self.run_script("install", "demo")
        self.run_script("install", "demo")
        self.run_script("install", "--check", "demo")
        self.profile.write_text("新的个人配置\n")
        self.assertEqual((self.link / "agents/openai.yaml").read_text(), "新的个人配置\n")

    def test_remove_requires_explicit_names_and_keeps_profile_for_reinstall(self):
        self.run_script("install")
        self.run_script("remove", fails=True)
        self.run_script("remove", "demo", "retro", fails=True)
        self.assertTrue(self.link.is_symlink())
        self.run_script("remove", "demo")
        self.assertFalse(self.link.is_symlink())
        self.assertFalse(self.vendor.exists())
        self.assertTrue((self.link.parent / "retro").is_symlink())
        self.assertTrue(self.profile.is_file())
        self.run_script("check", "demo", fails=True)
        self.run_script("remove", "demo")
        self.run_script("install", "demo")
        self.run_script("check")

    def test_foreign_directories_and_links_are_preserved(self):
        self.link.mkdir(parents=True)
        self.run_script("install", fails=True)
        self.run_script("remove", "demo", fails=True)
        self.assertFalse((self.home / ".codex").exists())
        self.link.rmdir()
        self.vendor.mkdir(parents=True)
        self.run_script("remove", "demo", fails=True)
        self.vendor.rmdir()
        self.run_script("install", "demo")
        self.link.unlink()
        self.link.symlink_to(self.upstream)
        self.run_script("check", "demo", fails=True)
        self.run_script("remove", "demo", fails=True)
        self.assertEqual(self.link.readlink(), self.upstream)
        self.assertTrue(self.vendor.is_dir())

    def test_check_reports_and_remove_cleans_skill_dropped_from_manifest(self):
        self.run_script("install")
        self.manifest.write_text("{}")
        self.profile.unlink()
        self.assertIn("remove.sh demo", self.run_script("check", fails=True))
        self.link.unlink()
        self.link.symlink_to(self.upstream)
        self.run_script("remove", "demo", fails=True)
        self.assertEqual(self.link.readlink(), self.upstream)
        self.link.unlink()
        self.link.symlink_to(self.vendor)
        self.run_script("remove", "demo")
        self.assertFalse(self.link.is_symlink())
        self.assertFalse(self.vendor.exists())
        self.run_script("check")

    def test_remove_protects_local_profile_replacing_link(self):
        self.run_script("install", "demo")
        local = self.vendor / "agents/openai.yaml"
        local.unlink()
        local.write_text("仅本机保存的配置\n")
        self.assertIn("备份", self.run_script("remove", "demo", fails=True))
        self.assertEqual(local.read_text(), "仅本机保存的配置\n")
        self.assertTrue(self.link.is_symlink())

    def test_failed_second_download_keeps_base_links_and_first_skill_ready(self):
        sources = json.loads(self.manifest.read_text())
        sources["missing"] = dict(sources["demo"], path="examples/missing", commit="0" * 40)
        self.manifest.write_text(json.dumps(sources))
        shutil.copytree(self.profile.parent, self.profile.parent.with_name("missing"))
        self.run_script("install", fails=True)
        self.assertTrue((self.home / ".codex/AGENTS.md").is_symlink())
        self.assertTrue((self.link.parent / "retro").is_symlink())
        self.run_script("check", "demo")
        self.assertFalse((self.link.parent / "missing").is_symlink())
        self.assertFalse((self.repo / "vendor/missing").exists())
        shutil.rmtree(self.vendor)  # 保留入口，模拟清理 vendor 后重装。
        self.run_script("install", fails=True)
        self.assertEqual((self.link / "agents/openai.yaml").readlink(), self.profile)

    def test_refuses_redirected_parents(self):
        (self.home / ".agents").symlink_to(self.upstream)
        self.run_script("install", "demo", fails=True)
        self.assertFalse((self.upstream / "skills").exists())
        (self.home / ".agents").unlink()
        (self.repo / "vendor").symlink_to(self.upstream)
        self.run_script("install", "demo", fails=True)
        self.assertFalse((self.upstream / "demo").exists())


class RepositoryProfiles(unittest.TestCase):
    def test_sources_match_profiles_and_invocation_policies(self):
        root = ROOT / "third-party"
        sources = json.loads((root / "sources.json").read_text())
        self.assertEqual(set(sources), {p.parent.name for p in root.glob("*/openai.yaml")})
        for name, source in sources.items():
            with self.subTest(name=name):
                self.assertEqual(Path(source["path"]).name, name)
                self.assertRegex(source["commit"], r"^[0-9a-f]{40}$")
                profile = yaml.safe_load((root / name / "openai.yaml").read_text())
                title = profile["interface"]["display_name"]
                self.assertTrue(title.startswith(("◇ ", "◆ ")))
                implicit = profile.get("policy", {}).get("allow_implicit_invocation", True)
                self.assertIs(implicit, title.startswith("◆ "))
