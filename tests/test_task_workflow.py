"""在隔离目录中通过命令入口验证开发任务，避免接触个人任务记录。"""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/task-context/scripts"))
import task
sys.path.pop(0)


class DevelopmentTask(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        root = patch.object(task, "ROOT", Path(home.name) / "tasks")
        root.start()
        self.addCleanup(root.stop)
        self.id = self.header("create", "订单", body="初始目标")["id"]

    def run_command(self, *args, body=""):
        output = StringIO()
        with (patch.object(sys, "argv", ["task.py", *args]),
              patch.object(sys, "stdin", StringIO(body)), redirect_stdout(output)):
            task.main()
        return output.getvalue()

    def header(self, *args, **kwargs):
        return json.loads(self.run_command(*args, **kwargs).splitlines()[0])

    def version(self, task_id=None):
        return self.header("show", task_id or self.id)["version"]

    def change(self, command, *args, task_id=None, **kwargs):
        return self.run_command(command, task_id or self.id, self.version(task_id), *args, **kwargs)

    def rejected(self, command, *args, task_id=None, **kwargs):
        version = self.version(task_id)
        with self.assertRaises(ValueError):
            self.change(command, *args, task_id=task_id, **kwargs)
        self.assertEqual(self.version(task_id), version)

    def revise(self, body):
        self.change("revise", "--change", "调整导出方式", "--reason", "数据量变化",
                    "--decision", "用户确认调整", "--impact", "复核下载", body=body)

    def test_workspace_filters_match_one_entry_and_keep_legacy_terms(self):
        web = dict(repository="web", worktree="/tmp/web copy", branch="feature/A")
        api = dict(repository="api", branch="feature/B")
        key = self.header("create", "订单", "--project", "旧项目", "--workspace", json.dumps(web),
                          "--workspace", json.dumps(api), body="交付")["id"]
        self.change("update", "--where", "原线索", task_id=key, body="核对订单")
        for query in (("--repository", "web"), ("--branch", "feature/B"), ("--worktree", "/tmp/web copy"),
                      ("旧项目", "原线索", "FEATURE/a", "--repository", "api", "--branch", "feature/B")):
            found = self.header("find", *query)
            self.assertEqual((found["id"], found["workspaces"]), (key, [web, api]))
        for query in (("--repository", "WEB"), ("--branch", "feature"), ("--worktree", "/tmp/web"),
                      ("--repository", "api", "--worktree", "/tmp/web copy"),
                      ("--repository", "web", "--branch", "feature/B")):
            self.assertEqual(self.run_command("find", *query), "")
        self.assertEqual(self.header("show", self.id)["workspaces"], [])
        self.assertNotIn("workspaces", self.header("show", key, "--definition-only"))

    def test_workspace_version_and_task_relationships(self):
        original = self.version()
        item = '{"repository":"web"}'
        self.change("workspaces", "--workspace", item)
        version = self.version()
        self.assertNotEqual(original, version)
        with self.assertRaisesRegex(ValueError, "版本冲突"):
            self.run_command("update", self.id, original, body="旧状态")
        self.change("workspaces", "--clear")
        self.assertNotEqual(self.version(), original)
        with self.assertRaisesRegex(ValueError, "版本冲突"):
            self.run_command("workspaces", self.id, version, "--workspace", item)
        self.change("workspaces", "--workspace", item)
        self.assertNotEqual(self.version(), version)
        child = self.header("create", "独立交付", "--workspace", item, body="子任务")["id"]
        self.change("link", child)
        self.assertFalse(self.header("show", child)["stale"])
        self.change("update", task_id=child, body="交接")
        self.change("unlink", child)
        self.assertTrue(self.header("show", child)["stale"])
        self.change("workspaces", "--workspace", '{"repository":"api"}', task_id=child)
        self.assertTrue(self.header("show", child)["stale"])
        self.assertEqual(self.header("show", self.id)["workspaces"], [json.loads(item)])
        self.change("close", "已完成")
        self.rejected("workspaces", "--clear")

    def test_invalid_workspace_does_not_replace_valid_data(self):
        item = '{"repository":"web"}'
        self.change("workspaces", "--workspace", item)
        for invalid in ([], {}, {"repository": None}, {"repository": "https://token@host/item"},
                        {"repository": "git@host:item"}, {"repository": "a", "worktree": "../a"},
                        {"repository": "a", "branch": "HEAD"}, {"repository": "a", "branch": "bad..ref"},
                        {"repository": "a", "where": "/a"}, {"repository": "a", "branch": ""}):
            self.rejected("workspaces", "--workspace", json.dumps(invalid))
        self.rejected("workspaces", "--workspace", item, "--workspace", item)
        with self.assertRaises(ValueError):
            task.workspace_json('{"repository":"web","repository":"api"}')
        self.assertEqual(self.header("show", self.id)["workspaces"], [json.loads(item)])

    def test_workspace_check_is_read_only_and_does_not_mix_branches(self):
        a = dict(repository="web", worktree="/a", branch="one")
        b = dict(repository="web", worktree="/b", branch="two")
        self.change("workspaces", "--workspace", json.dumps(a), "--workspace", json.dumps(b))
        version = self.version()
        for current in (a, b, dict(a, branch="two"), dict(a, branch=None), dict(a, repository="api")):
            with patch.object(task, "current_workspace", return_value=current):
                row = self.header("show", self.id, "--current-only")
                self.assertEqual("workspace_warning" in row, current not in (a, b))
                self.assertEqual(row["current_workspace"], current)
                self.assertEqual(row["workspaces"], [a, b])
                self.assertEqual(row["version"], version)
        with patch.object(task, "current_workspace", side_effect=FileNotFoundError):
            self.assertIn("workspace_warning", self.header("show", self.id))

    def test_brief_checks_workspace_and_revision_without_task_content(self):
        workspace = dict(repository="web", worktree="/a", branch="one")
        self.change("workspaces", "--workspace", json.dumps(workspace))
        self.change("publish", body="申请后允许下载")
        self.change("ticket", "T01", "--title", "下载", "--phase", "已完成",
                    "--note", "执行笔记", "--evidence", "核对结果", body="核对下载")
        self.change("update", "--stage", "审查", body="交接详情")
        with patch.object(task, "current_workspace", return_value=workspace):
            full = self.header("show", self.id)
            brief = json.loads(self.run_command("show", self.id, "--brief"))
            fields = ("id", "title", "project", "status", "stage", "version", "spec", "stale",
                      "workspaces", "current_workspace")
            self.assertEqual(brief, {key: full[key] for key in fields})
        with patch.object(task, "current_workspace", return_value=dict(workspace, branch="two")):
            moved = self.header("show", self.id, "--brief")
            self.assertEqual(moved["version"], brief["version"])
            self.assertIn("workspace_warning", moved)
        self.revise("调整申请条件")
        self.assertTrue(self.header("show", self.id, "--brief")["stale"])

    def test_repository_identity_across_worktrees_and_clones(self):
        for origin in ("https://user:secret@host/team/web.git?token=private", "git@host:team/web.git"):
            self.assertEqual(task.repository_name(origin, "/copy/.git", ()), "web")
            self.assertEqual(task.repository_name(origin, "/copy/.git", {"host/team/web"}), "host/team/web")
        self.assertEqual(task.repository_name("", "/source/web/.git", ()), "web")

    def test_workspace_updates_keep_parent_review_and_ticket_evidence(self):
        self.change("publish", body="上级约束")
        child = self.header("create", "导出", "--spec", body="子任务契约")["id"]
        self.change("link", child)
        self.change("ticket", "T01", "--title", "下载", "--phase", "已完成", "--evidence", "已核对",
                    task_id=child, body="核对下载")
        self.change("update", "--parent-spec", f"{self.id}@1", task_id=child, body="沿用上级约束")
        self.revise("上级约束有变")
        before = self.header("progress", child)
        self.assertTrue(before["parent_review"])
        brief = self.header("show", child, "--brief")
        self.assertTrue(brief["parent_review"])
        self.assertEqual(brief["parent_basis"], f"{self.id}@1")
        self.assertEqual(brief["parent_spec"], f"{self.id}@2")
        self.change("workspaces", "--workspace", '{"repository":"web"}', task_id=child)
        self.assertEqual(self.header("progress", child), before)
        self.assertEqual(self.header("show", child, "--ticket", "T01")["ticket"]["evidence"], "已核对")

    def test_workspace_corruption_is_not_treated_as_an_unbound_task(self):
        version = self.version()
        path = task.ROOT / self.id / "workspaces.json"
        path.write_text("{}", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.run_command("workspaces", self.id, version, "--clear")
        self.assertEqual(path.read_text(encoding="utf-8"), "{}")
        path.unlink()
        path.symlink_to("missing")
        with self.assertRaises(ValueError):
            self.run_command("find")

    def test_gg_work_rechecks_task_after_query_without_holding_a_lock(self):
        self.change("gg-work", "--add", "REQ-12")
        for save in (False, True):
            version = self.version()

            def concurrent_change(ref):
                self.assertEqual(ref, "REQ-12")
                self.run_command("update", self.id, version, body="另一会话的交接")
                return {"status": "开发中"}

            with patch.object(task.gg_work, "fetch", side_effect=concurrent_change):
                with self.assertRaisesRegex(ValueError, "版本冲突"):
                    self.run_command("check-gg-work", self.id, *(("--record", version) if save else ()))
            self.assertIn("另一会话的交接", self.run_command("show", self.id))
            self.assertEqual(self.header("show", self.id)["gg_work_checked_at"], {"REQ-12": None})

    def test_gg_work_links_do_not_propagate_or_change_spec_review(self):
        self.change("publish", body="上级约束")
        self.change("gg-work", "--add", "REQ-12")
        child = self.header("create", "下载", "--spec", "--gg-work", "BUG-34", body="子任务契约")["id"]
        self.change("link", child)
        self.change("update", "--parent-spec", f"{self.id}@1", task_id=child, body="依据上级")
        self.revise("调整父级范围")
        self.assertTrue(self.header("show", self.id)["stale"])
        self.assertEqual(self.header("show", self.id)["gg_work"], ["REQ-12"])
        self.assertEqual(self.header("show", child)["gg_work"], ["BUG-34"])
        self.change("gg-work", "--add", "REQ-12", task_id=child)
        self.assertTrue(self.header("show", child)["parent_review"])
        self.change("gg-work", "--remove", "REQ-12")
        self.assertTrue(self.header("show", self.id)["stale"])
        self.assertEqual(self.header("find", "--gg-work", "REQ-12")["id"], child)

    def test_map_before_publication_and_review_isolation(self):
        self.change("update", "--stage", "需求讨论", "--phase", "待确认", body="待决定")
        version = self.version()
        self.change("discussion", body="未定方案")
        self.assertNotEqual(self.version(), version)
        self.assertIn("未定方案", self.run_command("show", self.id, "--discussion"))
        self.assertNotIn("total", self.header("progress", self.id))
        self.rejected("ticket", "T01", "--title", "下载", body="待讨论")
        self.change("publish", body="正式方案")
        self.rejected("publish", body="重复生成")
        self.rejected("discussion", body="覆盖历史")
        self.rejected("update", body="直接沿用")
        self.change("update", "--rechecked", "--stage", "实施计划", body="内部进展")
        self.rejected("update", "--step", "已完成", "读代码", body="冒充实施")
        current = self.run_command("show", self.id, "--current-only", "--definition-only")
        self.assertIn("正式方案", current)
        for hidden in ("初始目标", "未定方案", "内部进展"):
            self.assertNotIn(hidden, current)
        self.assertIn("初始目标", self.run_command("show", self.id))

    def test_ticket_contract_is_independent_of_implementation_results(self):
        self.change("publish", body="申请后允许下载")
        self.change("ticket", "T01", "--title", "申请", "--phase", "已完成",
                    "--evidence", "请求通过", body="其他工作的正文")
        contract = "对应条款 2。下载文件应包含已选订单，通过下载接口验证。"
        self.change("ticket", "T02", "--title", "下载", "--after", "T01", body=contract)
        query = ("show", self.id, "--ticket", "T02", "--definition-only")
        before = self.run_command(*query)
        self.change("ticket", "T02", "--phase", "已完成", "--note", "实施者判断",
                    "--evidence", "文件验证通过")
        self.change("update", "--stage", "审查", "--phase", "进行中", body="内部交接")
        self.assertEqual(self.run_command(*query), before)
        self.revise("下载时重新校验权限")
        header, body = self.run_command(*query).split("\n", 1)
        self.assertEqual(json.loads(header), {
            "id": self.id, "spec": "2", "ticket_id": "T02",
            "ticket": {"title": "下载", "spec": "1", "after": ["T01"]},
        })
        self.assertEqual(body.strip(), contract)
        full = self.header("show", self.id, "--ticket", "T02")["ticket"]
        self.assertEqual((full["phase"], full["note"], full["evidence"]), ("已完成", "实施者判断", "文件验证通过"))
        with self.assertRaises(ValueError):
            self.run_command("show", self.id, "--definition-only", "--ticket", "T99")

    def test_revisions_survive_revert_and_closure(self):
        self.id = self.header("create", "完整", "--spec", body="同步")["id"]
        self.rejected("publish", body="异步")
        self.rejected("revise", body="异步")
        self.rejected("revise", "--reason", " ", "--decision", "决定", "--impact", "导出",
                      "--change", "调整", body="异步")
        self.revise("异步")
        self.revise("同步")
        self.change("close", "已完成")
        history = [json.loads(line) for line in self.run_command("history", self.id).splitlines()]
        self.assertEqual([r["spec"] for r in history], ["1", "2", "3"])
        for rev in history[1:]:
            self.assertEqual(rev["reason"], "数据量变化")
            self.assertIn("recorded_at", rev)
        for n, content in enumerate(("同步", "异步", "同步"), 1):
            self.assertEqual(self.run_command("history", self.id, "--spec", str(n)).splitlines()[-1], content)
        self.rejected("ticket", "T01", "--title", "关闭后新增", body="禁止")

    def test_ticket_dependencies_evidence_and_stale_plan(self):
        self.change("publish", body="下载")
        self.change("ticket", "T01", "--title", "申请", body="验证请求")
        self.change("ticket", "T02", "--title", "下载", "--after", "T01", body="验证文件")
        self.assertEqual(self.header("progress", self.id)["ready"], ["T01"])
        self.rejected("ticket", "T03", "--title", "未知", "--after", "T04", body="无效")
        self.rejected("ticket", "T01", "--after", "T02")
        self.rejected("ticket", "T02", "--phase", "进行中")
        self.rejected("ticket", "T01", "--phase", "已完成")
        version = self.version()
        self.change("ticket", "T01", "--phase", "已完成", "--evidence", "请求验证通过")
        with self.assertRaises(ValueError):
            self.run_command("update", self.id, version, body="覆盖")
        self.assertEqual(self.header("progress", self.id)["ready"], ["T02"])
        self.assertIn("验证请求", self.run_command("show", self.id, "--ticket", "T01"))
        self.assertNotIn("请求验证通过", self.run_command("show", self.id, "--definition-only"))
        self.change("ticket", "T02", "--phase", "已完成", "--evidence", "下载验证通过")
        self.change("update", "--stage", "审查", "--phase", "进行中", body="审查中")
        row = self.header("progress", self.id)
        self.assertEqual((row["done"], row["total"], row["phase"], row["stage"]), (2, 2, "进行中", "审查"))
        self.revise("新下载方式")
        self.assertNotIn("done", self.header("progress", self.id))
        self.change("ticket", "T02", "--phase", "未开始", body="复核下载方式")
        self.assertTrue(self.header("show", self.id)["stale"])
        self.change("update", "--rechecked", "--stage", "实施与验证", body="请求仍有效，重新验证下载")
        self.assertEqual(self.header("progress", self.id)["done"], 1)
        self.assertNotIn("下载验证通过", self.run_command("show", self.id, "--ticket", "T02"))

    def test_reorder_keeps_review_phase_until_stage_changes(self):
        self.change("publish", body="导出与预览")
        for key, title in (("T01", "导出"), ("T02", "预览")):
            self.change("ticket", key, "--title", title, "--phase", "已完成",
                        "--evidence", title + "通过", body=title)
        self.change("update", "--stage", "审查", "--phase", "进行中", body="审查中")
        order = ("--step", "Ticket", "T02", "--step", "Ticket", "T01")
        self.change("update", *order, body="先看预览")
        row = self.header("progress", self.id)
        self.assertEqual([item["id"] for item in row["items"]], ["T02", "T01"])
        self.assertEqual((row["done"], row["total"], row["stage"], row["phase"]), (2, 2, "审查", "进行中"))
        self.change("update", *order, "--stage", "交付与验收", body="审查结束")
        self.assertEqual(self.header("progress", self.id)["phase"], "待确认")

    def test_reorder_mixed_steps_distinguishes_duplicate_steps_from_plan_changes(self):
        child = self.header("create", "联调", body="独立验收")["id"]
        self.change("link", child)
        ref = ("--step", "子任务", child)
        step = ("--step", "已完成", "核对")
        self.change("update", *ref, *step, *step, "--stage", "审查", "--phase", "阻塞", body="缺少材料")
        self.change("update", *step, *ref, *step, body="仅重排")
        self.assertEqual(self.header("progress", self.id)["phase"], "阻塞")
        self.change("update", *step, *ref, body="移除一项核对")
        self.assertEqual(self.header("progress", self.id)["phase"], "进行中")

    def test_reorder_cancel_and_child_acceptance(self):
        self.change("publish", body="交付")
        self.change("ticket", "T01", "--title", "导出", body="验证导出")
        child = self.header("create", "联调", body="独立验收")["id"]
        self.change("link", child)
        self.rejected("update", "--step", "子任务", child, body="丢失 Ticket")
        self.change("update", "--step", "子任务", child, "--step", "Ticket", "T01", body="调整顺序")
        self.assertEqual(self.header("progress", self.id)["items"][0]["id"], child)
        self.change("ticket", "T01", "--phase", "已取消", "--note", "并入联调")
        row = self.header("progress", self.id)
        self.assertEqual((row["done"], row["total"]), (0, 1))
        self.assertEqual(row["cancelled"][0]["id"], "T01")
        self.run_command("close", child, self.header("show", child)["version"], "已完成")
        self.assertEqual(self.header("progress", self.id)["done"], 1)
        self.assertEqual(self.header("progress", self.id)["status"], "进行中")

    def test_revision_during_acceptance_drops_unconfirmed_stage_and_phase(self):
        self.change("publish", body="以创建权限为准")
        self.change("ticket", "T01", "--title", "下载", "--phase", "已完成",
                    "--evidence", "旧规则验证通过", body="校验创建权限")
        self.change("update", "--stage", "交付与验收", "--phase", "待确认", body="待验收")
        self.revise("每次下载重新校验权限")
        self.rejected("ticket", "T01", "--phase", "已完成")
        self.change("ticket", "T01", "--phase", "未开始", body="校验实时权限")
        self.change("update", "--rechecked", body="因权限变化重新打开，尚未获准实施")
        row = self.header("progress", self.id)
        self.assertEqual(row["phase"], "未开始")
        self.assertNotIn("stage", row)
        self.assertEqual(row["ready"], ["T01"])

    def test_handoff_during_recheck_preserves_stale_plan(self):
        self.change("publish", body="导出和下载")
        self.change("ticket", "T01", "--title", "申请", "--phase", "已完成",
                    "--evidence", "请求通过", body="验证申请")
        self.change("ticket", "T02", "--title", "下载", body="验证文件")
        self.change("update", "--stage", "实施与验证", body="待下载")
        self.rejected("update", "--keep-stale", body="尚未修订")
        self.revise("下载时复核权限")
        before = self.header("show", self.id)
        for option in (("--rechecked",), ("--stage", "审查"), ("--phase", "待确认"),
                       ("--clear-steps",), ("--where", "新位置"), ("--clear-parent-spec",)):
            self.rejected("update", "--keep-stale", *option, body="不能顺带改动")
        note = "v2 已复核申请，下载权限待确认，下次从 T02 继续"
        self.change("update", "--keep-stale", body=note)
        after = self.header("show", self.id)
        self.assertIn(note, self.run_command("show", self.id, "--current-only"))
        self.assertTrue(after["stale"])
        self.assertNotEqual(before["version"], after["version"])
        for key in ("based_on", "steps", "stage", "tickets"):
            self.assertEqual(after[key], before[key])
        self.assertTrue({"ready", "done", "total"}.isdisjoint(self.header("progress", self.id)))
        with self.assertRaises(ValueError):
            self.run_command("update", self.id, before["version"], "--keep-stale", body="旧会话覆盖")
        self.rejected("update", body="尚未复核")
        self.change("update", "--rechecked", "--stage", "实施与验证", body="已确认下载权限")
        row = self.header("progress", self.id)
        self.assertEqual((row["done"], row["total"], row["ready"]), (1, 2, ["T02"]))

    def test_shared_parent_contract_requires_scoped_review(self):
        self.change("publish", body="下载按创建权限，独立提供帮助页")
        child = self.header("create", "下载", "--spec", body="遵循上级下载权限")["id"]
        other = self.header("create", "帮助", "--spec", body="说明用法")["id"]
        for target in (child, other):
            self.change("link", target)
            self.change("ticket", "T01", "--title", "交付", task_id=target, body="验证功能")
        self.change("ticket", "T02", "--title", "文件排版", task_id=child, body="验证布局")
        basis = self.header("show", child)["parent_spec"]
        self.assertEqual(basis, f"{self.id}@1")
        self.change("update", "--parent-spec", basis, task_id=child, body="下载权限沿用父任务约定")
        self.change("update", body="仅调整父任务进度")
        self.assertEqual(self.header("progress", child)["ready"], ["T01", "T02"])
        definition = self.run_command("show", child, "--definition-only")
        self.revise("下载时重新校验权限，帮助页保持原样")
        rows = {r["id"]: r for r in map(json.loads, self.run_command("progress", self.id, "--tree").splitlines())}
        self.assertTrue(rows[child]["parent_review"])
        self.assertNotIn("ready", rows[child])
        self.assertEqual(rows[other]["ready"], ["T01"])
        self.assertTrue(rows[self.id]["items"][0]["parent_review"])
        view = self.header("show", child, "--ticket", "T01")
        self.assertTrue(view["parent_review"])
        self.assertFalse(view["stale"])
        self.assertEqual((view["parent_basis"], view["parent_spec"]), (basis, f"{self.id}@2"))
        self.rejected("update", "--parent-spec", basis, task_id=child, body="旧版本不得确认")
        self.change("ticket", "T01", "--phase", "阻塞", "--note", "待确认权限变更", task_id=child)
        self.change("update", "--parent-spec", view["parent_spec"], task_id=child, body="仅下载需要复核")
        self.assertEqual(self.header("progress", child)["ready"], ["T02"])
        self.assertEqual(self.run_command("show", child, "--definition-only"), definition)

    def test_parent_basis_does_not_transfer_on_relink(self):
        self.change("publish", body="甲的共享条件")
        other = self.header("create", "乙", "--spec", body="另一份 v1")["id"]
        child = self.header("create", "子项", body="交付")["id"]
        basis = f"{self.id}@1"
        self.rejected("update", "--parent-spec", basis, task_id=child, body="尚未关联")
        self.change("link", child)
        self.change("update", "--parent-spec", basis, task_id=child, body="按甲执行")
        self.change("link", child, "--from", self.id, self.version(), task_id=other)
        self.assertTrue(self.header("show", child)["parent_review"])
        self.rejected("update", "--rechecked", "--parent-spec", basis, task_id=child, body="误用甲")
        self.change("update", "--rechecked", "--clear-parent-spec", task_id=child, body="不依赖乙")
        child_state = self.header("show", child)
        self.assertNotIn("parent_basis", child_state)
        self.assertNotIn("parent_review", child_state)
        self.assertFalse(child_state["stale"])

    def test_ticket_promotion_preserves_other_dependencies_and_waits_for_delivery(self):
        self.change("publish", body="导出")
        self.change("ticket", "T01", "--title", "申请", body="验证申请接口")
        self.change("ticket", "T02", "--title", "格式", body="确认格式")
        self.change("ticket", "T03", "--title", "下载", "--after", "T01", "T02", body="下载文件")
        child = self.header("create", "申请", "--spec", body="交付接口")["id"]
        self.change("link", child)
        self.change("ticket", "T03", "--phase", "阻塞", "--note", f"等待子任务 {child} 接口验证通过",
                    "--after", "T02")
        self.change("ticket", "T01", "--phase", "已取消", "--note", f"转子任务 {child}")
        blocked = self.header("show", self.id, "--ticket", "T03")["ticket"]
        self.assertEqual(blocked["after"], ["T02"])
        self.assertIn(child, blocked["note"])
        self.change("ticket", "T02", "--phase", "已完成", "--evidence", "格式验证通过")
        self.assertEqual(self.header("progress", self.id)["ready"], [])
        self.change("ticket", "T01", "--title", "申请接口", "--phase", "已完成",
                    "--evidence", "接口验证通过", task_id=child, body="申请接口")
        self.assertEqual(self.header("progress", self.id)["ready"], [])
        self.change("ticket", "T03", "--phase", "未开始")
        row = self.header("progress", self.id)
        self.assertEqual((row["ready"], row["done"], row["total"]), (["T03"], 1, 3))
        self.assertEqual(self.header("progress", child)["phase"], "待确认")

    def test_dependency_changes_and_real_blockers(self):
        self.change("publish", body="可下载文件")
        self.change("ticket", "T01", "--title", "申请", body="验证请求")
        self.change("ticket", "T02", "--title", "下载", "--after", "T01", body="验证下载")
        self.rejected("ticket", "T01", "--phase", "已取消", "--note", "合并")
        self.rejected("ticket", "T02", "--phase", "阻塞")
        self.change("ticket", "T02", "--phase", "阻塞", "--note", "缺少样例")
        self.change("ticket", "T02", "--clear-after")
        self.change("ticket", "T01", "--phase", "已取消", "--note", "合并")
        self.rejected("ticket", "T01", "--phase", "未开始")
        self.assertEqual(self.header("progress", self.id)["ready"], [])
        self.assertIn("缺少样例", self.run_command("show", self.id, "--ticket", "T02"))
        self.change("ticket", "T02", "--phase", "未开始")
        self.assertEqual(self.header("progress", self.id)["ready"], ["T02"])

    def test_rework_reopens_downstream_first_and_restores_ready_in_order(self):
        self.change("publish", body="导出、下载、历史下载和帮助")
        self.change("ticket", "T01", "--title", "申请", "--phase", "已完成",
                    "--evidence", "请求通过", body="申请导出")
        self.change("ticket", "T02", "--title", "下载", "--after", "T01", "--phase", "已完成",
                    "--evidence", "下载通过", body="下载文件")
        self.change("ticket", "T03", "--title", "历史下载", "--after", "T02", "--phase", "已完成",
                    "--evidence", "历史下载通过", body="重新下载历史文件")
        self.change("ticket", "T04", "--title", "帮助", "--phase", "已完成",
                    "--evidence", "帮助页可见", body="查看帮助")

        self.rejected("ticket", "T01", "--phase", "进行中")
        self.rejected("ticket", "T02", "--phase", "未开始")
        self.change("ticket", "T03", "--phase", "进行中")
        self.rejected("ticket", "T02", "--phase", "未开始")
        self.change("ticket", "T03", "--phase", "未开始")
        self.change("ticket", "T02", "--phase", "未开始")
        self.change("ticket", "T01", "--phase", "进行中")
        row = self.header("progress", self.id)
        self.assertEqual((row["done"], row["total"], row["ready"]), (1, 4, []))
        self.assertEqual(row["items"][1]["waiting_for"], ["T01"])
        self.assertEqual(row["items"][2]["waiting_for"], ["T02"])
        help_ticket = self.header("show", self.id, "--ticket", "T04")["ticket"]
        self.assertEqual((help_ticket["phase"], help_ticket["evidence"]), ("已完成", "帮助页可见"))

        self.change("ticket", "T01", "--phase", "已完成", "--evidence", "请求复验通过")
        self.assertEqual(self.header("progress", self.id)["ready"], ["T02"])
        self.change("ticket", "T02", "--phase", "已完成", "--evidence", "下载复验通过")
        self.assertEqual(self.header("progress", self.id)["ready"], ["T03"])
        self.change("ticket", "T03", "--phase", "已完成", "--evidence", "历史下载复验通过")
        self.assertEqual(self.header("progress", self.id)["done"], 4)

    def test_rework_clears_ticket_evidence_but_preserves_handoff(self):
        self.change("publish", body="导出")
        self.change("ticket", "T01", "--title", "导出", "--phase", "已完成", "--note", "仅验小批量",
                    "--evidence", "报告 A", body="导出符合筛选条件的订单")
        handoff = "T01 小批量验证见报告 A，大批量超时待修复"
        self.change("update", "--stage", "实施与验证", body=handoff)
        self.change("ticket", "T01", "--phase", "进行中")
        reopened = self.header("show", self.id, "--ticket", "T01")["ticket"]
        self.assertNotIn("note", reopened)
        self.assertNotIn("evidence", reopened)
        self.rejected("ticket", "T01", "--phase", "已完成")
        self.change("ticket", "T01", "--phase", "已完成", "--evidence", "报告 B 覆盖大小批量")
        result = self.header("show", self.id, "--ticket", "T01")["ticket"]
        self.assertEqual(result["evidence"], "报告 B 覆盖大小批量")
        self.assertIn(handoff, self.run_command("show", self.id, "--current-only"))

    def test_retry_after_interrupted_spec_and_ticket_writes(self):
        self.change("publish", body="第一版")
        write = task.write_file

        def fail_on_current(path, *args):
            if path.name in ("definition.md", "state.md"):
                raise OSError("模拟目标文件写入失败")
            write(path, *args)

        before = self.version()
        with patch.object(task, "write_file", fail_on_current):
            with self.assertRaises(OSError):
                self.revise("第二版")
            with self.assertRaises(OSError):
                self.change("ticket", "T01", "--title", "重试", body="验收条件")
        self.assertEqual(self.version(), before)
        self.assertEqual(len(self.run_command("history", self.id).splitlines()), 1)
        self.revise("第二版")
        self.change("ticket", "T01", "--title", "重试", body="验收条件")
        self.assertEqual(len(self.run_command("history", self.id).splitlines()), 2)
        self.assertEqual(self.header("progress", self.id)["total"], 1)
