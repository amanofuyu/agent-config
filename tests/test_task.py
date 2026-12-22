"""通过独立的临时 HOME 验证任务脚本的读写与进度汇总。"""

import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "skills/task-context/scripts/task.py"


class TaskCLI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)

    def cli(self, *args, body="", reject=False):
        result = subprocess.run(
            [sys.executable, "-I", SCRIPT, *args], cwd=self.home,
            env={**os.environ, "HOME": str(self.home)}, input=body,
            capture_output=True, encoding="utf-8", timeout=10,
        )
        if reject:
            self.assertIn(result.returncode, (1, 2), args)
            self.assertNotIn("Traceback", result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def header(self, *args, **kwargs):
        return json.loads(self.cli(*args, **kwargs).splitlines()[0])

    def create(self, title, *args):
        return self.header("create", title, *args, body="交付" + title)["id"]

    def version(self, task):
        return self.header("show", task)["version"]

    def change(self, command, task, *args, **kwargs):
        self.cli(command, task, self.version(task), *args, **kwargs)

    def assert_counts(self, task, done, total):
        progress = self.header("progress", task)
        self.assertEqual((progress["id"], progress["done"], progress["total"]), (task, done, total))
        return progress

    def assert_uncounted(self, task):
        progress = self.header("progress", task)
        self.assertNotIn("done", progress)
        self.assertNotIn("total", progress)

    def test_legacy_record(self):
        # 固定旧版文件和对应版本，避免用新脚本生成兼容性样本。
        task = "aaaaaaaaaaaaaaaa"
        directory = self.home / ".local/share/agent-tasks" / task
        directory.mkdir(parents=True)
        (directory / "definition.md").write_text(
            '<!-- {"title": "旧任务", "project": "", "status": "进行中", '
            '"revision": "1111111111111111"} -->\n\n旧定义\n', encoding="utf-8")
        (directory / "state.md").write_text(
            '<!-- {"based_on": "7d582b0f11d0a3307a059870", "where": "旧项目", '
            '"revision": "2222222222222222"} -->\n\n旧状态\n', encoding="utf-8")
        self.assertFalse(self.header("show", task)["stale"])
        self.assert_uncounted(task)
        self.change("update", task, "--step", "进行中", "开发", body="新状态")
        self.assertEqual(self.header("find", "旧项目")["id"], task)
        self.assert_counts(task, 0, 1)

    def test_parent_changes_require_fresh_version_and_acyclic_tree(self):
        root = self.create("总任务")
        child = self.create("开发", "--parent", root)
        leaf = self.create("联调", "--parent", child)
        original = self.version(root)
        for parent in (root, leaf, "0" * 16):
            self.cli("parent", root, original, parent, reject=True)
        self.assertEqual(self.version(root), original)
        old = self.version(leaf)
        self.change("update", leaf, body="联调中")
        self.cli("parent", leaf, old, root, reject=True)
        self.assertEqual(self.header("show", leaf)["parent_id"], child)
        self.change("parent", leaf, root)
        self.assertEqual(self.header("show", leaf)["parent_id"], root)
        self.change("parent", leaf, "-")
        self.assertFalse(self.header("show", leaf).get("parent_id"))
        self.assert_uncounted(child)
        self.assert_counts(root, 0, 1)

    def test_missing_or_closed_parent(self):
        closed = self.create("归档")
        self.change("close", closed, "已完成")
        task = self.create("待归类")
        for parent in ("0" * 16, closed):
            self.cli("create", "无效子任务", "--parent", parent, body="定义", reject=True)
            self.change("parent", task, parent, reject=True)
        self.assertEqual(self.cli("find", "无效子任务"), "")
        self.change("parent", closed, task, reject=True)

    def test_concurrent_relationship_change_cannot_bypass_root_lock(self):
        parent = self.create("甲")
        child = self.create("乙")
        root = self.home / ".local/share/agent-tasks"
        fd = os.open(root, os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            self.change("parent", child, parent, reject=True)
            self.cli("create", "丙", "--parent", parent, body="新增子任务", reject=True)
        finally:
            os.close(fd)
        self.assert_uncounted(parent)
        self.change("parent", parent, child)
        self.change("parent", child, parent, reject=True)

    def test_unique_step_slot_and_order(self):
        task = self.create("上线")
        self.change("update", task, "--step", "未开始", "联调", "--step", "未开始", "上线",
                    body="先联调再上线")
        for name in ("联调 ", " 联调"):
            self.cli("create", name, "--parent", task, body="错误标题", reject=True)
        child = self.create("准备环境", "--parent", task, "--for-step", "联调")
        for name in ("联调", "不存在"):
            self.cli("create", "其他", "--parent", task, "--for-step", name, body="冲突", reject=True)
        self.change("update", task, "--step", "已完成", "联调", "--step", "未开始", "联调",
                    body="重复", reject=True)
        summary = self.assert_counts(task, 0, 2)
        self.assertEqual([i["name"] for i in summary["items"]], ["联调", "上线"])
        self.assertEqual(summary["items"][0]["id"], child)

    def test_blocked_descendant_and_cancellation_do_not_close_other_tasks(self):
        root = self.create("上线")
        self.change("update", root, "--step", "未开始", "联调", body="原计划")
        child = self.create("联调", "--parent", root)
        leaf = self.create("准备环境", "--parent", child)
        self.change("update", leaf, "--phase", "阻塞", body="不公开的工作笔记")
        self.assertEqual(self.assert_counts(root, 0, 1)["phase"], "阻塞")
        self.assertNotIn(leaf, self.cli("progress", root))
        self.change("close", child, "已取消")
        summary = self.assert_counts(root, 0, 1)
        self.assertEqual(summary["phase"], "未开始")
        self.assertEqual(summary["cancelled"][0]["id"], child)
        tree = self.cli("progress", root, "--tree")
        self.assertNotIn("不公开的工作笔记", tree)
        rows = {r["id"]: r for r in map(json.loads, tree.splitlines())}
        self.assertEqual(rows[leaf]["phase"], "阻塞")
        self.assertNotIn("done", rows[leaf])

    def test_steps_preserved_until_cleared_and_isolated_from_definition(self):
        task = self.create("发布")
        definition = self.cli("show", task, "--definition-only")
        self.change("update", task, "--step", "已完成", "开发", "--step", "进行中", "联调",
                    "--step", "未开始", "上线", "--step", "阻塞", "部署",
                    "--step", "待确认", "验收", body="检查发布条件")
        self.change("update", task, body="等候反馈")
        self.assert_counts(task, 1, 5)
        self.assertEqual(self.cli("show", task, "--definition-only"), definition)
        version = self.version(task)
        self.cli("update", task, version, "--clear-steps", reject=True)
        self.cli("update", task, version, "--step", "未知", "开发", body="错误状态", reject=True)
        self.cli("update", task, version, "--clear-steps", body="重新规划")
        self.assert_uncounted(task)

    def test_stale_steps_require_recheck(self):
        task = self.create("导出")
        self.change("update", task, "--step", "已完成", "导出表格", body="已核验")
        self.change("revise", task, body="增加导出格式")
        self.assertTrue(self.header("show", task)["stale"])
        self.assert_uncounted(task)
        self.change("update", task, body="沿用旧状态", reject=True)
        self.change("update", task, "--rechecked", body="旧格式仍有效")
        self.assert_counts(task, 1, 1)

    def test_later_steps_do_not_hide_a_blocker_or_pending_decision(self):
        root = self.create("上线")
        child = self.create("发布", "--parent", root)
        for phase in ("阻塞", "待确认"):
            self.change("update", child, "--step", phase, "联调", "--step", "未开始", "发版",
                        body="联调通过后才能发版")
            self.assertEqual(self.assert_counts(root, 0, 1)["phase"], phase)
        self.change("update", child, "--step", "阻塞", "联调", "--step", "进行中", "文档",
                    body="并行准备文档")
        self.assertEqual(self.assert_counts(root, 0, 1)["phase"], "进行中")

    def test_steps_replace_the_previous_standalone_phase(self):
        task = self.create("导出")
        self.change("update", task, "--phase", "阻塞", body="等待权限")
        self.change("update", task, "--step", "进行中", "开发", body="权限已开通")
        self.change("update", task, "--phase", "待确认", body="与现有步骤冲突", reject=True)
        self.change("update", task, "--clear-steps", body="继续工作，无需分步")
        self.assertEqual(self.header("progress", task)["phase"], "进行中")

    def test_tree_counts_direct_items_once_and_waits_for_acceptance(self):
        root = self.create("上线")
        self.change("update", root, "--step", "已完成", "方案", "--step", "进行中", "开发",
                    "--step", "未开始", "验收", body="分工")
        child = self.create("开发", "--parent", root)
        review = self.create("用户试用", "--parent", root, "--for-step", "验收")
        leaf = self.create("准备样例", "--parent", review)
        self.change("update", child, "--step", "已完成", "前端", "--step", "已完成", "后端",
                    body="等候确认")
        self.assertEqual(self.assert_counts(child, 2, 2)["phase"], "待确认")
        self.assertEqual(self.header("show", child)["status"], "进行中")
        self.assert_counts(root, 1, 3)
        self.change("close", child, "已完成")
        self.assert_counts(root, 2, 3)
        self.assert_counts(review, 0, 1)
        summary, descendants = self.cli("progress", root, "--tree").split("\n", 1)
        self.assertEqual(json.loads(summary)["id"], root)
        self.assertEqual([json.loads(line)["id"] for line in descendants.splitlines()],
                         [child, review, leaf])


if __name__ == "__main__":
    unittest.main()
