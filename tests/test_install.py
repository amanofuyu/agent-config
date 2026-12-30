"""用临时主目录和本地 Git 仓库验证安装、检查和移除。"""

import json
import os
from pathlib import Path
import shutil
import site
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]

CODEX_SETTINGS = """\
model_reasoning_effort = "xhigh"
plan_mode_reasoning_effort = "max"
model_auto_compact_token_limit = 160000
tool_output_token_limit = 5000

[agents]
default_subagent_reasoning_effort = "high"
"""

DEMO_PROFILE = """\
interface:
  display_name: "◇ 写作 · 校对稿件"
  short_description: "外装 · Demo｜交稿前检查用字、标点和前后表述是否一致。"
policy:
  allow_implicit_invocation: false
"""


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
        # 临时 HOME 隔离安装目标，同时允许脚本加载用户级 Python 依赖。
        self.env = dict(PATH=os.environ["PATH"], HOME=str(self.home), GIT_ALLOW_PROTOCOL="file",
                        PYTHONUSERBASE=site.getuserbase())
        self.codex = self.home / ".codex/config.toml"
        self.settings = self.repo / "global/codex.toml"
        (self.home / ".gitconfig").write_text(
            f'[url "{self.upstream.as_uri()}"]\n    insteadOf = https://github.com/example/tools.git\n')
        self.git("init", "-q")
        self.git("add", ".")
        self.git("-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "-qm", "初版")
        self.profile = self.repo / "third-party/demo/openai.yaml"
        self.profile.parent.mkdir(parents=True)
        self.profile.write_text(DEMO_PROFILE)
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

    def test_full_install_syncs_codex_and_check_only_reports_drift(self):
        self.settings.write_text(CODEX_SETTINGS)
        self.run_script("install")
        self.assertEqual(self.codex.read_bytes(), self.settings.read_bytes())
        self.assertEqual(self.codex.stat().st_mode & 0o777, 0o600)
        installed = self.codex.stat()
        self.run_script("install")
        self.assertEqual(self.codex.stat().st_ino, installed.st_ino)
        self.assertEqual(self.codex.stat().st_mtime_ns, installed.st_mtime_ns)
        self.settings.write_text(
            'model_reasoning_effort = "high"\nplan_mode_reasoning_effort = "xhigh"\n'
            'model_auto_compact_token_limit = 180000\ntool_output_token_limit = 6500\n\n'
            '[agents]\ndefault_subagent_reasoning_effort = "medium"\n')
        error = self.run_script("check", fails=True)
        self.assertIn("model_auto_compact_token_limit", error)
        self.assertIn("tool_output_token_limit", error)
        self.assertIn("model_reasoning_effort", error)
        self.assertIn("plan_mode_reasoning_effort", error)
        self.assertIn("agents.default_subagent_reasoning_effort", error)
        self.assertEqual(self.codex.read_text(), CODEX_SETTINGS)
        self.assertEqual(self.codex.stat().st_mtime_ns, installed.st_mtime_ns)
        self.run_script("install")
        self.assertEqual(self.codex.read_bytes(), self.settings.read_bytes())
        self.codex.unlink()
        self.run_script("check", fails=True)
        self.assertFalse(self.codex.exists())

    def test_codex_sync_preserves_personal_settings_and_nested_agent_tables(self):
        self.settings.write_text(CODEX_SETTINGS)
        self.codex.parent.mkdir()
        original = (
            '# 个人设置\r\nmodel = "custom"\r\n'
            'model_reasoning_effort = "low" # 日常\r\n'
            'plan_mode_reasoning_effort = "high"\r\n'
            'model_auto_compact_token_limit  = 120000 # 保留注释\r\n'
            'instructions = """\r\ntool_output_token_limit = 10\r\n"""\r\n'
            '\r\n[profiles.review]\r\ntool_output_token_limit = 1000\r\n'
            'model_reasoning_effort = "low"\r\n'
            '[agents]\r\nmax_concurrent_threads_per_session = 2\r\n'
            'default_subagent_reasoning_effort = "medium" # 默认值\r\n'
            '[agents.reviewer]\r\nconfig_file = "reviewer.toml"\r\n'
            '[projects."/tmp/demo"]\r\ntrust_level = "trusted"\r\n'
        )
        self.codex.write_bytes(original.encode())
        self.codex.chmod(0o640)
        self.run_script("install")
        self.run_script("check")
        expected = (original.replace('"low" # 日常', '"xhigh" # 日常')
                    .replace('plan_mode_reasoning_effort = "high"', 'plan_mode_reasoning_effort = "max"')
                    .replace('"medium" # 默认值', '"high" # 默认值')
                    .replace("120000", "160000")
                    .replace("\r\n\r\n[profiles", "\r\ntool_output_token_limit = 5000\r\n\r\n[profiles"))
        self.assertEqual(self.codex.read_bytes(), expected.encode())
        self.assertEqual(self.codex.stat().st_mode & 0o777, 0o640)

    def test_codex_install_upgrades_existing_limits_and_keeps_other_agent_options(self):
        self.settings.write_text(CODEX_SETTINGS)
        self.run_script("install")
        old = ('model_auto_compact_token_limit = 160000\ntool_output_token_limit = 5000\n\n'
               '[agents]\nenabled = true\n')
        self.codex.write_text(old)
        error = self.run_script("install", "--check", fails=True)
        self.assertIn("model_reasoning_effort", error)
        self.assertIn("plan_mode_reasoning_effort", error)
        self.assertIn("agents.default_subagent_reasoning_effort", error)
        self.assertNotIn("tool_output_token_limit", error)
        self.assertEqual(self.codex.read_text(), old)
        self.run_script("install")
        self.run_script("check")
        self.assertIn('[agents]\nenabled = true\ndefault_subagent_reasoning_effort = "high"', self.codex.read_text())

    def test_invalid_codex_files_block_install_before_writes(self):
        self.codex.parent.mkdir()
        for text in ("model = [", "tool_output_token_limit = 1\ntool_output_token_limit = 2\n",
                     "[tool_output_token_limit]\nvalue = 100\n", "model_reasoning_effort = 1\n",
                     "agents = false\n", "[agents]\ndefault_subagent_reasoning_effort = []\n"):
            with self.subTest(text=text):
                self.codex.write_text(text)
                self.assertIn(str(self.codex), self.run_script("install", fails=True))
                self.assertEqual(self.codex.read_text(), text)
                self.assertFalse((self.codex.parent / "AGENTS.md").is_symlink())
        self.codex.unlink()
        for text in ('model = "other"\n' + CODEX_SETTINGS, CODEX_SETTINGS + 'enabled = true\n',
                     CODEX_SETTINGS.split("[agents]")[0], CODEX_SETTINGS.replace('"max"', 'false')):
            with self.subTest(settings=text):
                self.settings.write_text(text)
                self.assertIn(str(self.settings), self.run_script("install", fails=True))
                self.assertFalse(self.codex.exists())

    def test_named_commands_skip_codex_and_full_install_refuses_config_symlinks(self):
        self.codex.parent.mkdir()
        target = self.home / "personal.toml"
        target.write_text("tool_output_token_limit = 9999\n")
        self.codex.symlink_to(target)
        self.run_script("install", "demo")
        self.run_script("check", "demo")
        self.run_script("remove", "demo")
        self.assertIn(str(self.codex), self.run_script("install", fails=True))
        self.assertEqual(self.codex.readlink(), target)
        self.assertEqual(target.read_text(), "tool_output_token_limit = 9999\n")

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

    def test_install_repository_root_without_git_metadata(self):
        self.git("mv", "examples/demo/SKILL.md", "examples/demo/agents", ".")
        self.git("-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "-qm", "技能移到根目录")
        self.git("config", "--global", "--add", f"url.{self.upstream.as_uri()}.insteadOf",
                 "https://github.com/example/demo.git")
        self.manifest.write_text(json.dumps({"demo": {
            "repo": "example/demo", "path": ".", "commit": self.git("rev-parse", "HEAD")
        }}))
        self.run_script("install")
        self.run_script("check")
        self.assertEqual(self.link.readlink(), self.vendor)
        self.assertEqual((self.link / "SKILL.md").read_bytes(), (self.upstream / "SKILL.md").read_bytes())
        self.assertFalse((self.vendor / ".git").exists())
        self.assertEqual((self.vendor / "agents/openai.yaml").readlink(), self.profile)
        self.run_script("remove", "demo")
        self.assertFalse(self.vendor.exists())
        self.assertTrue((self.upstream / "SKILL.md").is_file())

    def test_root_install_requires_explicit_dot_and_matching_repo_name(self):
        sources = json.loads(self.manifest.read_text())
        for repo, path in (("example/tools", "."), ("example/demo", ""), ("example/demo", "../demo")):
            with self.subTest(repo=repo, path=path):
                sources["demo"].update(repo=repo, path=path)
                self.manifest.write_text(json.dumps(sources))
                self.assertIn("请核对安装源", self.run_script("install", "demo", fails=True))
                self.assertFalse(self.vendor.exists())
                self.assertFalse(self.link.is_symlink())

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
        updated = DEMO_PROFILE.replace("校对稿件", "检查措辞")
        self.profile.write_text(updated)
        self.assertEqual((self.link / "agents/openai.yaml").read_text(), updated)
        self.run_script("check", "demo")

    def test_named_check_reports_bad_menu_without_rewriting_it(self):
        self.run_script("install", "demo")
        self.run_script("check", "demo")
        for old, new, field in (
            ("display_name", "title", "display_name"),
            ("写作 · ", "", "display_name"),
            ("写作 · ", "写作 · 校对 · ", "display_name"),
            ("校对稿件", " ", "display_name"),
            ("short_description", "description", "short_description"),
            ("外装", "自有", "short_description"),
            ("Demo｜", "｜", "short_description"),
            ("◇", "◆", "allow_implicit_invocation"),
            ("false", '"false"', "allow_implicit_invocation"),
            ("interface:", "interface: [", "YAML"),
        ):
            with self.subTest(change=(old, new)):
                broken = DEMO_PROFILE.replace(old, new)
                self.profile.write_text(broken)
                error = self.run_script("check", "demo", fails=True)
                self.assertIn(str(self.profile), error)
                self.assertIn(field, error)
                self.assertEqual(self.profile.read_text(), broken)

    def test_personal_menu_and_implicit_default(self):
        self.run_script("install")
        profile = self.repo / "skills/retro/agents/openai.yaml"
        profile.unlink()
        self.assertIn(str(profile), self.run_script("check", fails=True))
        self.run_script("check", "demo")
        manual = DEMO_PROFILE.split("policy:")[0].replace("外装", "自有")
        profile.write_text(manual)
        self.assertIn("allow_implicit_invocation", self.run_script("check", fails=True))
        automatic = manual.replace("◇", "◆")
        profile.write_text(automatic)
        self.run_script("check")
        profile.write_text(automatic + "policy:\n  allow_implicit_invocation: true\n")
        self.run_script("check")

    def test_check_detects_conflicting_invocation_name(self):
        self.run_script("install", "demo")
        skill = self.vendor / "SKILL.md"
        skill.write_text("---\nname: retro\n---\n")
        self.assertIn(str(skill), self.run_script("check", "demo", fails=True))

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
                directory = source["repo"] if source["path"] == "." else source["path"]
                self.assertEqual(Path(directory).name, name)
                self.assertRegex(source["commit"], r"^[0-9a-f]{40}$")
                profile = yaml.safe_load((root / name / "openai.yaml").read_text())
                title = profile["interface"]["display_name"]
                self.assertTrue(title.startswith(("◇ ", "◆ ")))
                implicit = profile.get("policy", {}).get("allow_implicit_invocation", True)
                self.assertIs(implicit, title.startswith("◆ "))
