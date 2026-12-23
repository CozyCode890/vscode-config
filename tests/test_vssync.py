"""Thử vssync trên hai máy giả lập: python tests/test_vssync.py"""
import json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "vssync.py"
FAKE = r'''
import sys, os, zipfile, json, pathlib
db = pathlib.Path(os.environ["FAKE_DB"]) / (sys.argv[1] + ".txt")
ids = set(db.read_text().split()) if db.exists() else set()
a = sys.argv[2:]
if a[0] == "--list-extensions": print("\n".join(sorted(ids)))
elif a[0] == "--uninstall-extension": ids.discard(a[1])
elif a[0] == "--install-extension":
    x = a[1]
    if x.endswith(".vsix"):
        p = json.loads(zipfile.ZipFile(x).read("extension/package.json")); x = p["publisher"] + "." + p["name"]
    if sys.argv[1] == "rscode" and "pylance" in x: sys.exit(1)
    ids.add(x)
db.write_text("\n".join(ids))
'''
SETTINGS = '''{
    // >>> windows
    "vim.im": "%s\\\\UniKey.exe",
    // <<< windows
    "editor.fontSize": 17,
    "editor.lineHeight": 1.5,
    "a.last": true
}
'''


class Machine:
    def __init__(self, root, os_name, clis):
        self.home = root / os_name / "tung"
        self.repo, self.db, bin_dir = self.home / "vscode-config", self.home / "db", self.home / "bin"
        self.db.mkdir(parents=True); bin_dir.mkdir()
        fake = bin_dir / "fake.py"; fake.write_text(FAKE)
        for c in clis:
            f = bin_dir / (c + (".cmd" if os.name == "nt" else ""))
            f.write_text(f'@"{sys.executable}" "{fake}" {c} %*\n' if os.name == "nt" else f'#!/bin/sh\nexec "{sys.executable}" "{fake}" {c} "$@"\n')
            f.chmod(0o755)
        git_dir = Path(shutil.which("git")).parent
        sysbin = [str(git_dir)] + ([str(git_dir.parent / "usr" / "bin"), str(git_dir.parent.parent / "usr" / "bin"), r"C:\Windows\System32"] if os.name == "nt" else ["/usr/bin", "/bin"])
        self.env = {**os.environ, "HOME": str(self.home), "USERPROFILE": str(self.home), "APPDATA": str(self.home / "roaming"),
                    "VSSYNC_OS": os_name, "FAKE_DB": str(self.db), "PATH": os.pathsep.join([str(bin_dir), *sysbin]),
                    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        self.env.pop("XDG_CONFIG_HOME", None)
        self.base = self.home / ("roaming" if os_name == "windows" else ".config")
        self.user = self.base / "Code" / "User"
        self.user.mkdir(parents=True)

    def git(self, *a): subprocess.run(["git", *a], env=self.env, check=True, capture_output=True)
    def sync(self, *a, code=0, stdin=""):
        r = subprocess.run([sys.executable, str(self.repo / "vssync.py"), *a], env=self.env, input=stdin, capture_output=True, text=True, encoding="utf-8")
        assert r.returncode == code, f"exit {r.returncode}\n{r.stdout}\n{r.stderr}"
        return r.stdout + r.stderr
    def ids(self, cli): p = self.db / f"{cli}.txt"; return set(p.read_text().split()) if p.exists() else set()
    def text(self, name="settings.json"): return (self.user / name).read_text(encoding="utf-8")
    def edit(self, old, new, name="settings.json"):
        t = self.text(name); assert old in t, (old, t)
        (self.user / name).write_text(t.replace(old, new), encoding="utf-8", newline="\n")


class Test(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.tmp, True)
        self.w, self.l = w, l = Machine(self.tmp, "windows", ["code"]), Machine(self.tmp, "linux", ["code", "rscode"])
        bare = self.tmp / "hub.git"; w.git("init", "-q", "--bare", "-b", "main", str(bare))
        w.git("init", "-q", "-b", "main", str(w.repo)); w.git("-C", str(w.repo), "remote", "add", "origin", str(bare))
        shutil.copy(SCRIPT, w.repo); (w.repo / ".gitattributes").write_text("* text eol=lf\nextensions.txt merge=union\n")
        ext = w.repo / "local-extensions" / "local.btn"; ext.mkdir(parents=True)
        (ext / "package.json").write_text('{"publisher":"local","name":"btn"}')
        (w.user / "settings.json").write_text(SETTINGS % str(w.home).replace("\\", "\\\\"), encoding="utf-8")
        (w.user / "keybindings.json").write_text('[\n    {\n        "key": "a",\n        "command": "x"\n    }\n]\n')
        (w.user / "snippets").mkdir(); (w.user / "snippets" / "py.json").write_text("{}\n")
        (w.db / "code.txt").write_text("local.btn\nms.pylance\nvim.vim")
        w.sync()
        (l.user / "settings.json").write_text('{"old": 1}'); (l.db / "code.txt").write_text("only.linux")
        l.git("clone", "-q", str(bare), str(l.repo)); self.first = l.sync(); w.sync()

    def test_join(self):
        w, l = self.w, self.l
        repo = (w.repo / "settings.json").read_text(encoding="utf-8")
        self.assertIn("{{HOME}}", repo); self.assertNotIn("tung", repo)
        self.assertIn('//~     "vim.im"', l.text()); self.assertNotIn("old", l.text())
        self.assertIn("UniKey.exe", w.text()); self.assertNotIn("{{HOME}}", w.text())
        self.assertTrue(any(p.read_text() == '{"old": 1}' for p in (l.home / "vscode-config-backup").rglob("settings.json")))
        self.assertTrue((l.user / "snippets" / "py.json").exists())
        self.assertEqual(l.ids("code"), {"local.btn", "ms.pylance", "vim.vim", "only.linux"})
        self.assertEqual(l.ids("rscode"), {"local.btn", "vim.vim", "only.linux"}); self.assertIn("ms.pylance", self.first)
        self.assertIn("only.linux", w.ids("code"))

    def test_shared_between_apps(self):
        rs = self.l.home / ".rscode" / "User" / "settings.json"
        if not (self.l.user / "settings.json").is_symlink(): self.skipTest("máy này không cho tạo liên kết")
        self.assertFalse(rs.is_symlink()); self.l.edit("17", "18"); self.assertIn("18", rs.read_text(encoding="utf-8"))

    def test_merge_different_settings(self):
        w, l = self.w, self.l
        w.edit('"editor.fontSize": 17', '"editor.fontSize": 16'); l.edit('"editor.lineHeight": 1.5', '"editor.lineHeight": 2')
        w.edit('"a.last": true,', '"a.last": true,\n    "w.new": 1'); l.edit('"a.last": true,', '"a.last": true,\n    "l.new": [1]')
        for m, k in ((w, "w"), (l, "l")):
            m.edit('    }', '    },\n    {\n        "key": "%s",\n        "command": "y"\n    }' % k, "keybindings.json") if '},' not in m.text("keybindings.json") else \
                m.edit('    },\n]', '    },\n    {\n        "key": "%s",\n        "command": "y"\n    }\n]' % k, "keybindings.json")
        w.sync(); l.sync(); w.sync()
        for s in ('"editor.fontSize": 16', '"editor.lineHeight": 2', '"w.new": 1', '"l.new": [1]'):
            self.assertIn(s, w.text()); self.assertIn(s, l.text())
        self.assertIn('"key": "w"', l.text("keybindings.json")); self.assertIn('"key": "l"', w.text("keybindings.json"))

    def test_conflict(self):
        w, l = self.w, self.l
        w.edit("17", "16"); w.sync(); l.edit("17", "15"); before = l.text()
        out = l.sync(code=2); self.assertIn("editor.fontSize", out); self.assertIn("15", out); self.assertIn("16", out)
        self.assertEqual(l.text(), before)
        l.sync("--pick", "2"); self.assertIn('"editor.fontSize": 16', l.text())

    def test_guards(self):
        w = self.w; head = lambda: subprocess.run(["git", "-C", str(w.repo), "rev-parse", "origin/main"], capture_output=True, text=True).stdout
        h = head()
        w.edit('"a.last": true', '"x.apiKey": "abcdef123456",\n    "a.last": true'); out = w.sync(code=2)
        self.assertIn("mật khẩu", out); self.assertNotIn("abcdef123456", out)
        w.edit('"x.apiKey": "abcdef123456"', '"x.path": "C:/Users/tung/a"'); self.assertIn("tên người dùng", w.sync(code=2))
        w.edit('"x.path": "C:/Users/tung/a",', '"x": ,'); self.assertIn("sai cú pháp", w.sync(code=2)); self.assertEqual(h, head())

    def test_uninstall_only_reminds(self):
        (self.w.db / "code.txt").write_text("local.btn\nms.pylance\nonly.linux"); self.w.sync()
        self.assertIn("vim.vim đã được gỡ", self.l.sync()); self.assertIn("vim.vim", self.l.ids("code"))
        self.l.sync(); self.w.sync(); self.assertNotIn("vim.vim", self.w.ids("code"))

    def test_offline(self):
        w = self.w; hub = self.tmp / "hub.git"; hub.rename(self.tmp / "away"); w.edit("17", "16")
        self.assertIn("Chưa kết nối", w.sync(code=1)); (self.tmp / "away").rename(hub); w.sync(); self.l.sync(); self.assertIn("16", self.l.text())

    def test_hook(self):
        w = self.w; log = self.tmp / "t.jsonl"; data = json.dumps({"transcript_path": str(log)})
        call = lambda path: json.dumps({"message": {"content": [{"type": "tool_use", "name": "Edit", "input": {"file_path": path}}]}}) + "\n"
        w.edit("17", "16"); log.write_text(call("C:/other/file.py")); self.assertEqual(w.sync("--hook", stdin=data), "")
        log.write_text(call("C:/x/Code/User/settings.json")); self.assertIn("Đã đồng bộ", json.loads(w.sync("--hook", stdin=data))["systemMessage"])
        self.assertEqual(w.sync("--hook", stdin=data), ""); self.l.sync(); self.assertIn("16", self.l.text())


if __name__ == "__main__":
    unittest.main()
