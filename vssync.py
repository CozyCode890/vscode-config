#!/usr/bin/env python3
"""vssync: dùng chung cấu hình VS Code và RSCode giữa các máy qua git.

  vssync              lấy thay đổi về, rồi gửi thay đổi lên
  vssync setup        chạy một lần trên máy mới
  vssync --pick 1,2   chọn sẵn cho từng chỗ lệch nhau (1 = máy này, 2 = máy kia)

File trong kho là bản "chuẩn"; file app đang dùng được sinh ra từ đó:
  - {{HOME}} thay cho thư mục người dùng
  - khối "// >>> windows" ... "// <<< windows" bị tắt trên Linux (và ngược lại với linux)
"""
import json, os, re, shutil, subprocess, sys, tempfile, time, zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent
STATE = REPO / ".git" / "vssync-state.json"
HOME = Path.home()
OS = os.environ.get("VSSYNC_OS") or ("windows" if os.name == "nt" else "linux")
FILES = {"settings.json": "{\n}\n", "keybindings.json": "[\n]\n"}
MISSING = object()


class Stop(Exception):
    """Dừng lại, không đụng tới cấu hình đang dùng. code 2 = cần người quyết định."""
    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


# ---------- app ----------

def config_base():
    if OS == "windows":
        return Path(os.environ["APPDATA"])
    return Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config")


def apps():
    """{lệnh: thư mục User} của các app có trên máy."""
    found = {}
    for cli, user in (("code", config_base() / "Code" / "User"), ("rscode", HOME / ".rscode" / "User")):
        if user.is_dir() or shutil.which(cli):
            user.mkdir(parents=True, exist_ok=True)
            found[cli] = user
    if not found:
        raise Stop("Không thấy VS Code hay RSCode trên máy này.")
    return found


def backup(paths):
    paths = [p for p in paths if p.exists()]
    if not paths:
        return
    target = HOME / "vscode-config-backup" / time.strftime("%Y%m%d-%H%M%S")
    for p in paths:
        dest = target / p.parent.parent.name / p.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(p, dest, dirs_exist_ok=True) if p.is_dir() else shutil.copy2(p, dest)
    print(f"  Đã sao lưu cấu hình cũ vào {target}")


def live_dir(found):
    """Thư mục chứa file thật. Có cả hai app thì file nằm bên RSCode, VS Code liên kết sang:
    RSCode chỉ theo dõi thư mục của chính nó, còn VS Code theo dõi được cả file liên kết."""
    if len(found) == 1:
        return next(iter(found.values()))
    code, rs = found["code"], found["rscode"]
    todo = [n for n in [*FILES, "snippets"] if not (code / n).is_symlink()]
    if not todo:
        return rs
    probe = code / ".vssync-probe"
    try:
        os.symlink(rs, probe, target_is_directory=True)
        probe.rmdir() if os.name == "nt" else probe.unlink()
    except OSError:
        print("! Chưa nối được RSCode với VS Code: Windows chưa cho tạo liên kết.\n"
              "  Bật Settings > System > For developers > Developer Mode rồi chạy lại vssync.")
        return code
    backup([d / n for n in todo for d in (code, rs)])
    for n in todo:
        src, dst = code / n, rs / n
        if src.exists():
            if dst.is_dir():
                shutil.rmtree(dst)
            shutil.move(str(src), str(dst))
        elif not dst.exists():
            dst.mkdir() if n == "snippets" else dst.write_text(FILES[n], encoding="utf-8")
        os.symlink(dst, src, target_is_directory=n == "snippets")
    print("  RSCode và VS Code giờ dùng chung một bộ file")
    return rs


# ---------- nội dung ----------

def read(path):
    return path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")


def write(path, text):
    # Ghi tại chỗ, không đổi tên file tạm: giữ được liên kết giữa hai app.
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def parse(text):
    """JSON có chú thích và dấu phẩy cuối."""
    string = r'"(?:\\.|[^"\\\n])*"'
    text = re.sub(string + r"|//[^\n]*|/\*.*?\*/", lambda m: m[0] if m[0][0] == '"' else " ", text, flags=re.S)
    text = re.sub(string + r"|,(?=\s*[}\]])", lambda m: m[0] if m[0][0] == '"' else "", text)
    return json.loads(text)


def map_blocks(text, foreign, other):
    out, block = [], None
    for line in text.split("\n"):
        mark = re.match(r"\s*// (>>>|<<<) (windows|linux)\s*$", line)
        if mark:
            block = mark[2] if mark[1] == ">>>" else None
            out.append(line)
        else:
            out.append(foreign(line) if block and block != OS else other(line))
    return "\n".join(out)


def to_repo(text):
    home = json.dumps(str(HOME), ensure_ascii=False)[1:-1]
    text = map_blocks(text, lambda l: re.sub(r"^\s*//~ ?", "", l), lambda l: l.replace(home, "{{HOME}}"))
    # Luôn có dấu phẩy cuối, để hai máy cùng thêm mục vào cuối file vẫn tự gộp được.
    return re.sub(r"(\"|\w|[}\]])(\s*\n[}\]]\s*)$", r"\1,\2", text)


def to_live(text):
    home = json.dumps(str(HOME), ensure_ascii=False)[1:-1]
    return map_blocks(text, lambda l: "//~ " + l if l.strip() else l, lambda l: l.replace("{{HOME}}", home))


def names(folder):
    snippets = folder / "snippets"
    found = [f"snippets/{p.name}" for p in snippets.iterdir() if p.suffix in (".json", ".code-snippets")] if snippets.is_dir() else []
    return [n for n in FILES if (folder / n).exists()] + sorted(found)


def check_json(folder):
    for n in names(folder):
        try:
            text = read(folder / n)
            if text.strip():
                parse(text)
        except ValueError as e:
            raise Stop(f"{n} đang sai cú pháp ({e}). Sửa xong rồi chạy lại vssync.", 2)


SECRET_VALUE = re.compile(
    r"gh[pousr]_\w{20,}|github_pat_\w{20,}|\bsk-[\w-]{20,}|AKIA[0-9A-Z]{16}|xox[abprs]-[\w-]{10,}|AIza[\w-]{30,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY|\beyJ[\w-]{10,}\.eyJ|://[^/\s:@\"]+:[^/\s@\"]+@")
SECRET_KEY = re.compile(
    r'"[^"]*(?:token|secret|passw(?:or)?d|api[-_.]?key|credential)s?"\s*:\s*"[^"\s]{8,}"', re.I)


def check_secrets():
    """Kho công khai: không gửi thứ giống khoá, hay đường dẫn chứa tên người dùng."""
    user = re.compile(r"(?:Users|home)[\\/]+" + re.escape(HOME.name) + r"\b", re.I)
    bad = []
    for name in git("ls-files", "-co", "--exclude-standard").splitlines():
        path = REPO / name
        if not path.is_file() or name == "vssync.py" or name.startswith("tests/"):
            continue
        for i, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if "vssync:ok" in line:
                continue
            what = "giống khoá/mật khẩu" if SECRET_VALUE.search(line) or SECRET_KEY.search(line) else \
                   "có tên người dùng trong đường dẫn" if user.search(line) else None
            if what:
                bad.append(f"  {name}:{i}: {what}")
    if bad:
        raise Stop("Chưa gửi gì, vì kho công khai mà có dòng đáng ngờ:\n" + "\n".join(bad) +
                   "\n  Xoá dòng đó, hoặc thêm // vssync:ok ở cuối dòng nếu nó an toàn.", 2)


# ---------- git ----------

def run_git(*args):
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")


def git(*args):
    r = run_git(*args)
    if r.returncode:
        raise Stop(f"git {args[0]} lỗi: {(r.stderr or r.stdout).strip()}")
    return r.stdout.strip()


def commit(message):
    check_secrets()
    git("add", "-A")
    if run_git("diff", "--cached", "--quiet").returncode:
        git("commit", "-qm", message)


def keyed(hunk):
    """{khoá: (giá trị, dòng)} nếu mọi dòng đều là một cài đặt trọn vẹn, ngược lại None."""
    out = {}
    for line in filter(str.strip, hunk.split("\n")):
        m = re.match(r'\s*("(?:\\.|[^"\\])*")\s*:\s*(.+?),?\s*$', line)
        try:
            key, value = json.loads(m[1]), json.loads(m[2])
        except (TypeError, ValueError):
            return None
        if key in out:
            return None
        out[key] = (value, line.rstrip().rstrip(",") + ",\n")
    return out


def both_added(name, ours, theirs):
    """Hai bên cùng chèn vào một chỗ những mục không đụng nhau: giữ cả hai."""
    try:
        if name == "keybindings.json":
            a, b = ({(e["key"], e.get("when")) for e in parse(f"[{h}\n]")} for h in (ours, theirs))
        else:
            a, b = (set(parse("{" + h + "\n}")) for h in (ours, theirs))
    except (ValueError, KeyError, TypeError):
        return None
    return None if a & b else ours + theirs


def resolve(name, text, choose):
    def fix(m):
        ours, base, theirs = m[1], m[2], m[3]
        o, b, t = keyed(ours), keyed(base), keyed(theirs)
        if None in (o, b, t):
            merged = both_added(name, ours, theirs) if not base.strip() else None
            return merged or (ours, theirs)[choose(name, ours.strip(), theirs.strip())]
        out = []
        for key in [*o, *(k for k in t if k not in o)]:
            vo, vb, vt = (d[key] if key in d else MISSING for d in (o, b, t))
            same = lambda x, y: x is y or (MISSING not in (x, y) and x[0] == y[0])
            if same(vo, vt) or same(vt, vb):
                pick = vo
            elif same(vo, vb):
                pick = vt
            else:
                show = lambda v: "(đã xoá)" if v is MISSING else json.dumps(v[0], ensure_ascii=False)
                pick = (vo, vt)[choose(f"{name}: {key}", show(vo), show(vt))]
            if pick is not MISSING:
                out.append(pick[1])
        return "".join(out)
    return re.sub(r"^<<<<<<<[^\n]*\n(.*?)^\|\|\|\|\|\|\|[^\n]*\n(.*?)^=======\n(.*?)^>>>>>>>[^\n]*\n",
                  fix, text, flags=re.S | re.M)


class Chooser:
    def __init__(self, picks, interactive):
        self.picks, self.interactive, self.open = list(picks), interactive, []

    def __call__(self, where, ours, theirs):
        question = f"! Hai máy cùng sửa {where}\n    [1] máy này: {ours}\n    [2] máy kia: {theirs}"
        if self.picks:
            return self.picks.pop(0) - 1
        if not self.interactive:
            self.open.append(question)
            return 0
        print(question)
        while True:
            answer = input("Chọn 1 hay 2: ").strip()
            if answer in ("1", "2"):
                return int(answer) - 1


def merge(chooser):
    """Gộp origin/main vào kho. File app đang dùng không bị đụng tới ở bước này."""
    if run_git("rev-parse", "-q", "--verify", "origin/main").returncode:
        return
    r = run_git("-c", "merge.conflictStyle=diff3", "merge", "-q", "--no-edit", "origin/main")
    if r.returncode == 0:
        return
    conflicted = git("diff", "--name-only", "--diff-filter=U").splitlines()
    if not conflicted:
        raise Stop(f"git merge lỗi: {(r.stderr or r.stdout).strip()}")
    try:
        for name in sorted(conflicted):
            path = REPO / name
            if path.exists():  # một bên xoá, một bên sửa: giữ bản đã sửa
                write(path, resolve(name, read(path), chooser))
        if chooser.open:
            n = ",".join("1" * len(chooser.open))
            raise Stop("\n".join(chooser.open) + f"\nCấu hình đang dùng vẫn giữ nguyên. Chọn bằng: vssync --pick {n}"
                       "  (mỗi số ứng với một chỗ ở trên, theo thứ tự)", 2)
        check_json(REPO)
        check_secrets()
        git("add", "-A")
        git("commit", "-qm", "Gộp thay đổi từ hai máy")
    except BaseException:
        run_git("merge", "--abort")
        raise


# ---------- extension ----------

def run_cli(cli, *args):
    exe = shutil.which(cli)
    if not exe:
        return None
    command, env = [exe], None
    if cli == "rscode" and exe.lower().endswith(".exe"):
        # Bản Microsoft Store: rscode.exe mở cửa sổ app, trừ khi được gọi đúng như bin/rscode.cmd của nó.
        command, env = [exe, "app/out/cli.js"], {**os.environ, "ELECTRON_RUN_AS_NODE": "1"}
    try:
        return subprocess.run([*command, *args], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    except subprocess.TimeoutExpired:
        return None


def installed(cli):
    r = run_cli(cli, "--list-extensions")
    if not r or r.returncode:
        print(f"! Không đọc được danh sách extension của {cli}, bỏ qua phần này.")
        return None
    return {l.strip().lower() for l in r.stdout.splitlines() if re.fullmatch(r"[\w-]+\.[\w.-]+", l.strip())}


def wanted():
    path = REPO / "extensions.txt"
    return set(read(path).split()) if path.exists() else set()


def pack(ext, folder):
    """Đóng gói extension tự làm trong local-extensions/ thành .vsix."""
    src = REPO / "local-extensions" / ext
    out = Path(folder) / f"{ext}.vsix"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="utf-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   + "".join(f'<Default Extension="{e}" ContentType="{t}"/>' for e, t in
                             (("json", "application/json"), ("js", "application/javascript"), ("svg", "image/svg+xml"), ("vsixmanifest", "text/xml"))) + "</Types>")
        for p in src.rglob("*"):
            if p.is_file():
                z.write(p, p.name if p.name == "extension.vsixmanifest" else f"extension/{p.relative_to(src).as_posix()}")
    return out


def record_extensions(have, seen):
    """Cài thêm/gỡ trên máy này -> sửa danh sách chung."""
    want = wanted()
    for cli, ids in have.items():
        before = set(seen.get(cli, []))
        for ext in ids - before:
            if ext.startswith("local.") and not (REPO / "local-extensions" / ext).is_dir():
                print(f"! {ext} là extension tự làm, chưa có trong local-extensions/ nên không gửi.")
            else:
                want.add(ext)
        want -= before - ids
    write(REPO / "extensions.txt", "".join(f"{e}\n" for e in sorted(want)))


def install_extensions(have, before):
    want = wanted()
    seen = {}
    for cli, ids in have.items():
        for ext in sorted((before - want) & ids):
            print(f"! {ext} đã được gỡ ở nơi khác, {cli} ở đây vẫn còn. Muốn gỡ: {cli} --uninstall-extension {ext}")
        missing = sorted(want - ids)
        if missing:
            with tempfile.TemporaryDirectory() as tmp:
                for ext in missing:
                    local = (REPO / "local-extensions" / ext).is_dir()
                    print(f"  {cli}: đang cài {ext}...", flush=True)
                    run_cli(cli, "--install-extension", str(pack(ext, tmp)) if local else ext)
            ids = installed(cli) or ids
            failed = [e for e in missing if e not in ids]
            if failed:
                print(f"! {cli} không cài được (kho của nó có thể không có): {', '.join(failed)}")
        seen[cli] = sorted(ids)
    return seen


# ---------- lệnh ----------

def snapshot(live):
    return {n: to_repo(read(live / n)) for n in names(live)}


def sync(picks=(), interactive=False):
    live = live_dir(found := apps())
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    have = {cli: ids for cli in found if (ids := installed(cli)) is not None}
    joining = not state and (REPO / "settings.json").exists()
    current = snapshot(live)
    if joining:  # máy mới: nhận cấu hình của kho, không ghi đè kho bằng cấu hình cũ của máy
        backup([live / n for n in FILES] + [live / "snippets"])
    else:
        check_json(live)
        for n in set(names(REPO)) - set(current):
            if n.startswith("snippets/"):
                (REPO / n).unlink()
        for n, text in current.items():
            write(REPO / n, text)
    known = wanted()
    record_extensions(have, state.get("seen", {}))
    commit(f"Cập nhật cấu hình từ {OS}")

    offline = None
    for attempt in range(2):
        start = run_git("rev-parse", "-q", "--verify", "HEAD").stdout.strip()
        fetch = run_git("fetch", "-q", "origin")
        if fetch.returncode:
            offline = fetch.stderr.strip()
            break
        remote = run_git("rev-parse", "-q", "--verify", "origin/main").stdout.strip()
        incoming = git("diff", "--stat", f"{git('merge-base', 'HEAD', remote)}..{remote}") if remote else ""
        merge(Chooser(picks, interactive))
        check_json(REPO)
        if incoming:
            print("↓ Lấy về:\n" + incoming)
        if git("rev-parse", "HEAD") == remote:
            break
        outgoing = git("diff", "--stat", remote, "HEAD") if remote else "toàn bộ cấu hình"
        push = run_git("push", "-q", "origin", "HEAD:refs/heads/main")
        if push.returncode == 0:
            if outgoing:
                print("↑ Gửi lên:\n" + outgoing)
            break
        offline = push.stderr.strip()
    else:
        raise Stop(f"Không gửi lên được: {offline}")

    if not joining and snapshot(live) != current:
        raise Stop("Cấu hình vừa bị sửa trong lúc đồng bộ. Chạy lại vssync.")
    target = names(REPO)
    for n in target:
        text = to_live(read(REPO / n))
        if not (live / n).exists() or read(live / n) != text:
            write(live / n, text)
    for n in set(names(live)) - set(target):
        if n.startswith("snippets/"):
            (live / n).unlink()
    if offline:
        seen = {**state.get("seen", {}), **{c: sorted(i) for c, i in have.items()}}
    else:
        seen = {**state.get("seen", {}), **install_extensions(have, known)}
    STATE.write_text(json.dumps({"seen": seen}, indent=1), encoding="utf-8")
    if offline:
        raise Stop(f"Chưa kết nối được GitHub, thay đổi đã lưu trên máy này và sẽ gửi ở lần sau.\n  {offline}")
    print("✓ Đã đồng bộ")


def hook():
    """Stop hook của Claude Code: chỉ đồng bộ nếu Claude đã đụng tới cấu hình trong phiên này."""
    data = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
    if data.get("stop_hook_active") or not STATE.exists():
        return 0
    touched = re.compile(r"(?:Code|\.rscode)[\\/]+User\b|keybindings\.json|install-extension", re.I)

    def tool_calls():
        with open(data["transcript_path"], encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"tool_use"' not in line:
                    continue
                entry = json.loads(line)
                content = (entry.get("message") or {}).get("content")
                for part in content if isinstance(content, list) else []:
                    if part.get("type") == "tool_use" and part.get("name") in ("Edit", "Write", "MultiEdit", "Bash", "PowerShell"):
                        inp = part.get("input") or {}
                        yield f"{entry.get('cwd', '')} {inp.get('file_path', '')} {inp.get('command', '')}"
    if not any(touched.search(c) for c in tool_calls()):
        return 0
    found = apps()
    changed = snapshot(live_dir(found)) != {n: read(REPO / n) for n in names(REPO)}
    if not changed:
        seen = json.loads(STATE.read_text(encoding="utf-8"))["seen"]
        changed = any((ids := installed(c)) is not None and sorted(ids) != seen.get(c) for c in found)
    if not changed:
        sys.stdout.truncate(0)  # không có gì để đồng bộ thì im lặng
        return 0
    sync()
    return 0


def setup():
    login = subprocess.run(["gh", "api", "user", "--jq", '"\\(.login) \\(.id)"'], capture_output=True, text=True) if shutil.which("gh") else None
    if not login or login.returncode:
        raise Stop("Cần GitHub CLI đã đăng nhập. Cài gh, chạy: gh auth login, rồi chạy lại.")
    name, uid = login.stdout.split()
    git("config", "user.name", name)
    git("config", "user.email", f"{uid}+{name}@users.noreply.github.com")
    git("config", "core.autocrlf", "false")
    git("config", "credential.https://github.com.helper", "!gh auth git-credential")

    bin_dir = HOME / ".local" / "bin"
    script = REPO / "vssync.py"
    python = "python" if os.name == "nt" else "python3"
    write(bin_dir / "vssync", f'#!/bin/sh\nexec {python} "{script.as_posix()}" "$@"\n')
    (bin_dir / "vssync").chmod(0o755)
    if os.name == "nt":
        (bin_dir / "vssync.cmd").write_text(f'@{python} "{script}" %*\n', encoding="utf-8")
    if str(bin_dir).lower() not in os.environ["PATH"].lower().replace("/", os.sep):
        print(f"! {bin_dir} chưa có trong PATH, thêm vào thì mới gõ được vssync.")

    claude = HOME / ".claude"
    if claude.is_dir():
        path = claude / "settings.json"
        conf = json.loads(read(path)) if path.exists() else {}
        stops = conf.setdefault("hooks", {}).setdefault("Stop", [])
        if "vssync.py" not in json.dumps(stops):
            if path.exists():
                shutil.copy2(path, claude / "settings.json.before-vssync")
            stops.append({"hooks": [{"type": "command", "command": f'{python} "{script.as_posix()}" --hook', "timeout": 300}]})
            write(path, json.dumps(conf, indent=2, ensure_ascii=False) + "\n")
            print("  Đã thêm hook cho Claude Code")
    sync(interactive=sys.stdin.isatty())


def main(args):
    is_hook = args == ["--hook"]
    if is_hook:  # stdout của hook phải là JSON
        import io
        real, sys.stdout = sys.stdout, io.StringIO()
    try:
        if is_hook:
            hook()
        elif args == ["setup"]:
            setup()
        elif len(args) == 2 and args[0] == "--pick" and re.fullmatch(r"[12](,[12])*", args[1]):
            sync(picks=map(int, args[1].split(",")))
        elif not args:
            sync(interactive=sys.stdin.isatty())
        else:
            print(__doc__)
            return 1
        code = 0
    except Stop as e:
        print(e, file=sys.stderr)
        code = e.code
    if is_hook:
        text, sys.stdout = sys.stdout.getvalue().strip("\0\n "), real
        if text and code == 0:
            print(json.dumps({"systemMessage": "vssync:\n" + text}, ensure_ascii=False))
        elif text:
            print(text, file=sys.stderr)
    return code


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
