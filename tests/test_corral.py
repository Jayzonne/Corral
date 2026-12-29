import ctypes
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ["CORRAL_DATA"] = str(Path(TMP.name) / "data")
sys.path.insert(0, str(ROOT))
import corral  # noqa: E402

corral.DATA.mkdir()
HERE = Path(__file__).parent
WINE = corral.WIN and hasattr(ctypes.windll.ntdll, "wine_get_version")


def wait(check, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(0.2)
    return False


class Translations(unittest.TestCase):
    def test_every_language_has_every_text(self):
        texts = {f.stem: json.loads(f.read_text(encoding="utf-8")) for f in (ROOT / "web/i18n").glob("*.json")}
        self.assertGreaterEqual(len(texts), 5)
        for lang, words in texts.items():
            self.assertEqual(set(words), set(texts["en"]), lang)
            for key, text in words.items():
                self.assertTrue(text.strip(), f"{lang}: {key}")
                self.assertEqual(sorted(re.findall(r"\{\w+\}", text)),
                                 sorted(re.findall(r"\{\w+\}", texts["en"][key])), f"{lang}: {key}")

    def test_every_code_is_translated(self):
        words = json.loads((ROOT / "web/i18n/en.json").read_text(encoding="utf-8"))
        source = (ROOT / "corral.py").read_text(encoding="utf-8")
        for code in re.findall(r'(?:UserError|note)\("(\w+)"', source):
            self.assertIn(code, words)


class Gpu(unittest.TestCase):
    def test_uses_the_busiest_engine(self):
        g = corral.Gpu()
        g.parse({"e": [["pid_5_luid_0_eng_0_engtype_3D", 40], ["pid_6_luid_0_eng_0_engtype_3D", 30],
                       ["pid_5_luid_0_eng_1_engtype_Copy", 5]], "m": [["pid_5_luid_0_phys_0", 100]]})
        self.assertEqual(g.usage([5, 6]), (70, 100))
        self.assertEqual(g.usage([7]), (0, 0))

    def test_no_reading_is_not_zero(self):
        self.assertEqual(corral.Gpu().usage([5]), (None, None))


class SnapshotTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=TMP.name)) / "Game"
        for d in ("Content", "Intermediate", "Plugins/P/Binaries"):
            (self.dir / d).mkdir(parents=True)
        (self.dir / "Game.uproject").write_text("{}")
        (self.dir / "Intermediate/cache").write_text("x")
        (self.dir / "Plugins/P/Binaries/p.dll").write_text("x")
        (self.dir / ".gitattributes").write_text("*.uasset filter=lfs text\n")
        self.asset = self.dir / "Content/niveau é.uasset"
        self.asset.write_bytes(b"one\r\ntwo\n")
        self.snaps = corral.Snapshots(self.dir.parent.name, self.dir)

    def test_restore_goes_to_a_new_folder(self):
        self.snaps.create("first", ["Unreal"])
        self.asset.write_bytes(b"changed")
        self.snaps.create("second", [])
        items = self.snaps.list()["items"]
        self.assertEqual([i["note"] for i in items], ["second", "first"])
        out = Path(self.snaps.restore(items[1]["sha"]))
        self.assertEqual((out / "Content/niveau é.uasset").read_bytes(), b"one\r\ntwo\n")
        self.assertEqual(self.asset.read_bytes(), b"changed")
        self.assertTrue((out / "Plugins/P/Binaries/p.dll").exists())
        self.assertFalse((out / "Intermediate").exists())
        self.assertNotEqual(str(out), self.snaps.restore(items[1]["sha"]))

    def test_refuses_unknown_snapshots_and_the_home_folder(self):
        with self.assertRaises(corral.UserError):
            self.snaps.restore("--force")
        with self.assertRaises(corral.UserError):
            corral.Snapshots("home", Path.home()).create("", [])


class McpTest(unittest.TestCase):
    def test_protocol(self):
        lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                 {"jsonrpc": "2.0", "method": "notifications/initialized"},
                 {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                 {"jsonrpc": "2.0", "id": 3, "method": "nope"},
                 {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "list_projects"}}]
        env = {**os.environ, "CORRAL_DATA": str(Path(TMP.name) / "nothing-here")}
        out = subprocess.run([sys.executable, str(ROOT / "corral_agent.py")], env=env, capture_output=True,
                             input=b"\n".join(json.dumps(x).encode() for x in lines) + b"\nnot json\n").stdout
        r = [json.loads(x) for x in out.splitlines()]
        self.assertEqual([x["id"] for x in r], [1, 2, 3, 4, None])
        self.assertEqual(r[0]["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("propose_project", [t["name"] for t in r[1]["result"]["tools"]])
        self.assertEqual(r[2]["error"]["code"], -32601)
        self.assertTrue(r[3]["result"]["isError"])


class Requests(unittest.TestCase):
    """Nothing an agent or a file asks for may take effect without the user."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=TMP.name))
        corral.manager = self.m = corral.Manager()
        self.m.seen = time.time() + 9999   # no window during tests
        self.app = {"name": "Tool", "command": sys.executable, "args": "--version"}

    def propose(self, **extra):
        return corral.agent_route("/agent/propose", {"by": "Bot", "name": "Game", "folder": str(self.dir),
                                                     "apps": [self.app], **extra})

    def mine(self):
        return [p for p in self.m.projects.values() if p.cfg["folder"] == str(self.dir)]

    def test_a_proposal_needs_approval(self):
        r = self.propose()
        self.assertEqual((r["status"], self.mine()), ("waiting", []))
        self.m.decide(r["request"], True)
        self.assertEqual(self.mine()[0].cfg["apps"][0]["name"], "Tool")
        with self.assertRaises(corral.UserError):
            self.m.decide(r["request"], True)

    def test_a_declined_proposal_changes_nothing(self):
        self.m.decide(self.propose()["request"], False)
        self.assertEqual(self.mine(), [])

    def test_a_change_keeps_the_old_setup_until_approved(self):
        self.m.decide(self.propose()["request"], True)
        before = self.mine()[0].cfg
        r = self.propose(apps=[self.app, {**self.app, "name": "Extra"}])
        self.assertEqual(self.mine()[0].cfg, before)
        self.m.decide(r["request"], True)
        apps = self.mine()[0].cfg["apps"]
        self.assertEqual([a["name"] for a in apps], ["Tool", "Extra"])
        self.assertEqual(apps[0]["id"], before["apps"][0]["id"])

    def test_programs_are_pinned_to_a_full_path(self):
        self.m.decide(self.propose()["request"], True)
        self.assertTrue(os.path.isabs(self.mine()[0].cfg["apps"][0]["command"]))
        with self.assertRaises(corral.UserError):
            self.propose(apps=[{"name": "x", "command": "no-such-program-here"}])

    def test_a_changed_file_is_asked_about_once(self):
        self.m.decide(self.propose()["request"], True)
        p = self.mine()[0]
        (self.dir / "corral.json").write_text(json.dumps({"name": "Game", "apps": [{**self.app, "name": "Sneaky"}]}))
        self.m.watch_manifests()
        self.m.watch_manifests()
        waiting = self.m.waiting()
        self.assertEqual((len(waiting), waiting[0]["by"]), (1, "corral.json"))
        self.assertEqual(p.cfg["apps"][0]["name"], "Tool")
        self.m.decide(waiting[0]["id"], False)
        self.m.watch_manifests()
        self.assertEqual(self.m.waiting(), [])
        corral.write_manifest(p)
        self.m.watch_manifests()
        self.assertEqual(self.m.waiting(), [])
        self.assertEqual(corral.read_manifest(self.dir)["apps"][0]["name"], "Tool")

    def test_agents_cannot_reach_the_interface_or_decide(self):
        for path in ("/agent/decide", "/agent/save", "/agent/settings", "/agent/delete"):
            self.m.decide(self.propose()["request"], True) if not self.mine() else None
            with self.assertRaises(corral.UserError):
                corral.agent_route(path, {"project": self.mine()[0].id, "approve": True})


@unittest.skipUnless(corral.WIN, "Windows only")
class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=TMP.name))
        self.answer, self.saved = self.dir / "answer", self.dir / "saved"
        corral.manager = self.m = corral.Manager()

    def tearDown(self):
        for p in self.m.projects.values():
            if p.job:
                p.job.terminate()
        time.sleep(0.5)

    def project(self, *kinds, **extra):
        apps = {"worker": {"name": "Worker", "command": sys.executable, "kind": "background",
                           "args": f'"{HERE / "fixture_worker.py"}"'},
                "window": {"name": "Editor", "command": sys.executable, "kind": "window",
                           "args": f'"{HERE / "fixture_window.py"}" "{self.answer}" "{self.saved}"'}}
        r = self.m.upsert({"name": "Test", "folder": str(self.dir), "apps": [apps[k] for k in kinds], **extra})
        return self.m.get(r["id"])

    def python(self, p):
        table = corral.process_table()
        return {i for i in p.pids() if table.get(i, (0, ""))[1].lower().startswith("python")}

    def test_stop_takes_detached_children_too(self):
        p = self.project("worker")
        p.start()
        self.assertTrue(wait(lambda: len(self.python(p)) >= 2), "the detached child escaped")
        pids = self.python(p)
        self.assertTrue(wait(lambda: "ready" in p.log_path(p.cfg["apps"][0]["id"]).read_text()))
        p.stop()
        self.assertTrue(wait(lambda: not p.job))
        self.assertFalse(pids & set(corral.process_table()))

    def test_stop_waits_for_the_save_box(self):
        p = self.project("window", "worker")
        p.start()
        self.assertTrue(wait(lambda: corral.windows_of(p.pids())), "no window")
        p.stop()
        self.assertTrue(wait(lambda: p.closing and "Save?" in p.closing["waiting"]))
        time.sleep(2)
        self.assertTrue(p.job, "stopped without waiting for an answer")
        self.answer.write_text("yes")
        self.assertTrue(wait(lambda: not p.job, 40))
        self.assertTrue(self.saved.exists(), "stopped before the work was saved")

    def test_stop_can_be_cancelled_then_forced(self):
        p = self.project("window")
        p.start()
        self.assertTrue(wait(lambda: corral.windows_of(p.pids())))
        p.stop()
        wait(lambda: p.closing["waiting"])
        p.cancel()
        self.assertTrue(wait(lambda: not p.closing))
        self.assertTrue(p.job)
        p.stop(force=True)
        self.assertTrue(wait(lambda: not p.job))

    def test_an_agent_cannot_stop_itself_without_approval(self):
        p = self.project("worker")
        self.m.seen = time.time() + 9999
        p.start()
        wait(lambda: self.python(p))
        inside = next(iter(self.python(p)))
        r = corral.agent_route("/agent/stop", {"project": p.id, "pid": inside})
        self.assertEqual(r["status"], "waiting")
        self.assertFalse(p.closing)
        self.m.decide(r["request"], True)
        self.assertTrue(wait(lambda: not p.job))

    def test_restart(self):
        p = self.project("worker")
        p.start()
        old = self.python(p)
        p.stop(restart=True)
        self.assertTrue(wait(lambda: p.job and not p.closing and self.python(p) - old))

    def test_recovers_projects_after_a_crash(self):
        p = self.project("worker")
        p.start()
        wait(lambda: len(self.python(p)) >= 2)
        self.m.save_state()
        pids = self.python(p)
        again = corral.manager = self.m = corral.Manager()
        again.recover()
        q = again.get(p.id)
        self.assertEqual(self.python(q), pids)
        q.stop()
        self.assertTrue(wait(lambda: not q.job))
        self.assertFalse(pids & set(corral.process_table()))

    def server(self, *kinds):
        """A real Corral in its own process, with one project running."""
        data = self.dir / "data"
        data.mkdir()
        p = self.project(*kinds)
        (data / "projects.json").write_text(json.dumps([p.cfg]))
        env = {**os.environ, "CORRAL_DATA": str(data), "CORRAL_PORT": "47899", "CORRAL_FROZEN_AFTER": "2"}
        s = subprocess.Popen([sys.executable, str(ROOT / "corral.py"), "--no-window"], env=env,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(s.kill)
        self.assertTrue(wait((data / "agent.json").exists))

        def call(path, header, body):
            req = urllib.request.Request("http://127.0.0.1:47899" + path, data=json.dumps(body).encode(),
                                         headers={"X-Corral": header})
            return json.load(urllib.request.urlopen(req))
        self.assertTrue(wait(lambda: self.reachable()))
        page = urllib.request.urlopen("http://127.0.0.1:47899/").read().decode()
        token = re.search(r'name="corral" content="([^"]+)"', page)[1]
        call("/api/start", token, {"id": p.id})
        time.sleep(4)   # long enough for the guard to see the project
        state = json.loads((data / "state.json").read_text())
        pids = {int(i) for i in state[p.id]["pids"]}
        self.assertTrue(pids)
        return s, pids, lambda path, body: call(path, token, body)

    @staticmethod
    def reachable():
        try:
            return urllib.request.urlopen("http://127.0.0.1:47899/ping").status == 200
        except OSError:
            return False

    def alive(self, pids):
        return pids & set(corral.process_table())

    def test_quitting_closes_everything(self):
        s, pids, call = self.server("worker")
        call("/api/quit", {})
        self.assertIsNotNone(s.wait(20))
        self.assertFalse(self.alive(pids))

    def test_a_crash_closes_everything_but_lets_work_be_saved(self):
        s, pids, call = self.server("window", "worker")
        s.kill()
        s.wait()
        time.sleep(5)
        self.assertTrue(self.alive(pids), "closed without waiting for the save box")
        self.answer.write_text("yes")
        self.assertTrue(wait(lambda: not self.alive(pids), 45))
        self.assertTrue(self.saved.exists())

    def guard_of(self, server):
        """The guard process, found by its command line."""
        out = []
        for p in corral.psutil.process_iter():
            try:
                if "--guard" in p.cmdline():
                    out.append(p)
            except (corral.psutil.Error, OSError):
                pass
        return out

    def tree(self, pid):
        table, group = corral.process_table(), [pid]
        for p in group:
            group += [c for c, (pp, _) in table.items() if pp == p and c not in group]
        return group

    def test_ending_the_process_tree_still_closes_everything(self):
        s, pids, call = self.server("worker")
        for pid in self.tree(s.pid):
            if pid not in pids:   # worst case for Corral: only its own processes are ended
                try:
                    corral.psutil.Process(pid).kill()
                except corral.psutil.Error:
                    pass
        self.assertTrue(wait(lambda: not self.alive(pids), 30))

    def test_the_guard_is_outside_corrals_process_tree(self):
        s, pids, call = self.server("window", "worker")
        guards = {p.pid for p in self.guard_of(s)}
        self.assertTrue(guards)
        self.assertFalse(guards & set(self.tree(s.pid)))

    def test_killing_corral_and_its_guard_closes_everything(self):
        s, pids, call = self.server("window", "worker")
        for p in self.guard_of(s):
            p.kill()
        s.kill()
        self.assertTrue(wait(lambda: not self.alive(pids), 15))

    def test_a_killed_guard_comes_back(self):
        s, pids, call = self.server("worker")
        old = self.guard_of(s)
        for p in old:
            p.kill()
        self.assertTrue(wait(lambda: {p.pid for p in self.guard_of(s)} - {p.pid for p in old}, 30))
        self.assertTrue(self.alive(pids), "the project must survive the guard")

    def test_a_frozen_corral_closes_everything(self):
        s, pids, call = self.server("worker")
        corral.psutil.Process(s.pid).suspend()
        self.assertTrue(wait(lambda: not self.alive(pids), 60))

    def test_the_setting_keeps_projects_open(self):
        s, pids, call = self.server("worker")
        call("/api/settings", {"close_all": False})
        call("/api/quit", {})
        s.wait(20)
        time.sleep(4)
        self.assertEqual(self.alive(pids), pids)
        for pid in pids:
            corral.psutil.Process(pid).kill()

    def test_recovers_without_the_guard(self):
        p = self.project("worker")
        p.start()
        wait(lambda: len(self.python(p)) >= 2)
        self.m.save_state()
        state = json.loads((corral.DATA / "state.json").read_text())
        state[p.id]["job"] = None
        (corral.DATA / "state.json").write_text(json.dumps(state))
        again = corral.manager = self.m = corral.Manager()
        again.recover()
        self.assertEqual(self.python(again.get(p.id)), self.python(p))

    @unittest.skipIf(WINE, "Wine reports no per-process CPU time")
    def test_cpu_reading_and_limit(self):
        p = self.project("worker")
        p.start()
        wait(lambda: len(self.python(p)) >= 2)

        def cpu(seconds=4):
            p.sample(self.m.gpu)
            time.sleep(seconds)
            p.sample(self.m.gpu)
            return p.history[-1]["cpu"]
        cpu(1)
        one_core = 100 / corral.NCPU
        free = cpu()
        self.assertGreater(free, one_core * 0.6)
        p.cfg["cpu_limit"] = max(1, one_core / 5)
        p.apply_limits()
        self.assertIsNone(p.message)
        time.sleep(1)
        self.assertLess(cpu(), free * 0.5)
        p.cfg["cpu_limit"] = None
        p.apply_limits()
        time.sleep(1)
        self.assertGreater(cpu(), one_core * 0.6)

    def test_adopts_a_program_that_is_already_open(self):
        p = self.project("worker")
        app = p.cfg["apps"][0]
        out = subprocess.Popen([sys.executable, str(HERE / "fixture_worker.py")], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            corral.GENERIC, generic = set(), corral.GENERIC
            wait(lambda: any(pp == out.pid for pp, _ in corral.process_table().values()))
            p.adopt(app["id"], out.pid)
            self.assertGreaterEqual(len(self.python(p)), 2)
            p.stop()
            self.assertIsNotNone(out.wait(15))
        finally:
            corral.GENERIC = generic
            out.kill()


if __name__ == "__main__":
    unittest.main()
