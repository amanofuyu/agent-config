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

    def create(self, title):
        return self.header("create", title, body="交付" + title)["id"]

    def create_child(self, parent, title, *args):
        child = self.create(title)
        self.change("link", parent, child, *args)
        return child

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
        return progress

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

    def test_legacy_parent_pointer_cannot_silently_drop_work(self):
        root = self.create("交付")
        self.change("update", root, "--step", "已完成", "方案", body="还有开发任务")
        child = self.home / ".local/share/agent-tasks" / "bbbbbbbbbbbbbbbb"
        child.mkdir()
        meta = dict(title="开发", parent_id=root, status="进行中", revision="2" * 16)
        (child / "definition.md").write_text(f"<!-- {json.dumps(meta)} -->\n\n开发\n", encoding="utf-8")
        self.assertEqual(self.cli("progress", root, reject=True), "")

    def test_links_require_a_single_parent_and_acyclic_tree(self):
        root = self.create("总任务")
        child = self.create_child(root, "开发")
        leaf = self.create_child(child, "联调")
        for parent, target in ((root, root), (leaf, root), (root, child), (root, leaf)):
            self.change("link", parent, target, reject=True)
        self.change("unlink", root, leaf, reject=True)
        self.assertEqual(self.header("show", leaf)["parent_id"], child)
        self.assert_counts(root, 0, 1)

    def test_move_checks_both_parent_versions_and_preserves_child(self):
        old = self.create("原计划")
        new = self.create("新计划")
        child = self.create("联调")
        self.change("update", child, body="联调中")
        original = self.version(child)
        definition = self.cli("show", child, "--definition-only")
        self.change("link", old, child)
        self.assertTrue(self.header("show", child)["stale"])
        self.change("update", child, "--rechecked", body="联调中")
        version_in_old = self.version(child)
        stale_old, stale_new = self.version(old), self.version(new)
        self.change("update", old, body="保留原计划说明")
        self.change("update", new, body="保留新计划说明")
        current_old, current_new = self.version(old), self.version(new)
        for source, dest in ((stale_old, current_new), (current_old, stale_new)):
            self.cli("link", new, dest, child, "--from", old, source, reject=True)
        self.assertEqual(self.header("show", child)["parent_id"], old)
        self.cli("link", new, current_new, child, "--from", old, current_old)
        self.assert_uncounted(old)
        self.assertIn("保留原计划说明", self.cli("show", old))
        self.assertIn("保留新计划说明", self.cli("show", new))
        self.assertEqual(self.header("show", child)["parent_id"], new)
        self.assertEqual(self.cli("show", child, "--definition-only"), definition)
        self.cli("unlink", new, current_new, child, reject=True)
        self.change("link", old, child, "--from", new, self.version(new))
        self.assertTrue(self.header("show", child)["stale"])
        self.cli("update", child, version_in_old, "--rechecked", body="旧版本不得恢复", reject=True)
        self.change("unlink", old, child)
        self.assertNotEqual(self.version(child), original)
        self.assertNotIn("parent_id", self.header("show", child))
        self.assertIn("联调中", self.cli("show", child))
        self.assertEqual(self.cli("show", child, "--definition-only"), definition)
        self.assert_uncounted(new)

    def test_create_is_independent_and_link_rejects_missing_or_closed_tasks(self):
        closed = self.create("归档")
        self.change("close", closed, "已完成")
        task = self.create("待归类")
        self.cli("create", "无效子任务", "--parent", task, body="定义", reject=True)
        self.assertEqual(self.cli("find", "无效子任务"), "")
        self.change("link", closed, task, reject=True)
        self.change("link", task, closed, reject=True)
        self.change("link", task, "0" * 16, reject=True)
        self.cli("link", "0" * 16, self.version(task), task, reject=True)

    def test_concurrent_relationship_change_cannot_bypass_root_lock(self):
        parent = self.create("甲")
        child = self.create("乙")
        linked = self.create_child(parent, "丙")
        version = self.version(parent)
        root = self.home / ".local/share/agent-tasks"
        fd = os.open(root, os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            self.cli("link", parent, version, child, reject=True)
            self.cli("unlink", parent, version, linked, reject=True)
            self.assertNotIn("parent_id", self.header("show", linked, "--definition-only"))
        finally:
            os.close(fd)
        self.assertEqual(self.version(parent), version)
        self.change("link", child, parent)
        self.change("link", parent, child, reject=True)

    def test_matching_names_append_and_only_explicit_positions_replace(self):
        task = self.create("上线")
        self.change("update", task, "--step", "已完成", "联调", "--step", "未开始", "联调",
                    body="分批联调")
        child = self.create_child(task, "联调")
        self.assertEqual(self.assert_counts(task, 1, 3)["items"][2]["id"], child)
        other = self.create("准备环境")
        version = self.version(task)
        for index in ("0", "3", "4"):
            self.cli("link", task, version, other, "--replace", index, reject=True)
        self.cli("link", task, version, other, "--replace", "1")
        self.assertEqual(self.header("show", task)["steps"],
                         [{"task_id": other}, ["未开始", "联调"], {"task_id": child}])
        self.assert_counts(task, 0, 3)
        self.change("unlink", task, other)
        self.assert_counts(task, 0, 2)

    def test_update_can_reorder_but_not_add_remove_or_replace_links(self):
        task = self.create("上线")
        first = self.create_child(task, "联调")
        second = self.create_child(task, "联调")
        a = ("--step", "子任务", first)
        b = ("--step", "子任务", second)
        extra = ("--step", "子任务", self.create("其他"))
        version = self.version(task)
        for steps in (a, a + extra, a + b + extra, a + b + a):
            self.cli("update", task, version, *steps, body="越权修改关系", reject=True)
        self.cli("update", task, version, *b, "--step", "已完成", "复核", *a, body="调整顺序")
        self.change("update", task, body="保留计划")
        self.assert_counts(task, 1, 3)
        self.change("update", task, "--clear-steps", body="仅保留子任务")
        self.assertEqual([item["id"] for item in self.assert_counts(task, 0, 2)["items"]],
                         [second, first])

    def test_blocked_descendant_and_cancellation_do_not_close_other_tasks(self):
        root = self.create("上线")
        self.change("update", root, "--step", "未开始", "联调", body="原计划")
        child = self.create_child(root, "联调", "--replace", "1")
        leaf = self.create_child(child, "准备环境")
        self.change("update", leaf, "--phase", "阻塞", body="不公开的工作笔记")
        self.assertEqual(self.assert_counts(root, 0, 1)["phase"], "阻塞")
        self.change("update", root, "--phase", "未开始", body="仍有子任务", reject=True)
        self.assertNotIn(leaf, self.cli("progress", root))
        self.change("close", child, "已取消")
        self.change("update", root, "--phase", "待确认", body="等待确定新范围")
        summary = self.assert_uncounted(root)
        self.assertEqual(summary["phase"], "待确认")
        self.assertEqual(self.header("show", root)["steps"], [{"task_id": child}])
        self.assertEqual(summary["cancelled"][0]["id"], child)
        tree = self.cli("progress", root, "--tree")
        self.assertNotIn("不公开的工作笔记", tree)
        rows = {r["id"]: r for r in map(json.loads, tree.splitlines())}
        self.assertEqual(rows[child]["status"], "已取消")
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

    def test_current_only_omits_original_without_changing_state_or_version(self):
        task = self.create("导出")
        self.assertEqual(self.cli("show", task, "--current-only"), self.cli("show", task))
        self.change("update", task, body="表格已核验")
        self.change("revise", task, body="增加 PDF 导出")
        full = self.cli("show", task)
        current = self.cli("show", task, "--current-only")
        self.assertIn("交付导出", full)
        self.assertNotIn("交付导出", current)
        self.assertIn("增加 PDF 导出", current)
        self.assertIn("表格已核验", current)
        header = json.loads(current.splitlines()[0])
        self.assertTrue(header["stale"])
        self.assertEqual(header, json.loads(full.splitlines()[0]))

        self.assertIn("交付导出", self.cli("show", task, "--definition-only"))
        meta, body = self.cli("show", task, "--definition-only", "--current-only").split("\n", 1)
        self.assertNotIn("version", json.loads(meta))
        self.assertEqual(body.strip(), "增加 PDF 导出")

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
        child = self.create_child(root, "发布")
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
        child = self.create_child(root, "开发", "--replace", "2")
        review = self.create_child(root, "用户试用", "--replace", "3")
        leaf = self.create_child(review, "准备样例")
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
