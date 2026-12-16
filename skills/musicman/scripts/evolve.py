"""Prepare, verify and propose reviewed text changes to freemandealer/musicman."""
import argparse
import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.parse import urlencode

REPO = "freemandealer/musicman"
BASE = "main"
SITE = "github.com"
ROOT = f"repos/{REPO}"
REMOTES = {f"https://{SITE}/{REPO}", f"git@{SITE}:{REPO}", f"ssh://git@{SITE}/{REPO}"}
ALLOWED = re.compile(r"(?:README\.md|tests/test_[a-z0-9_]+\.py|skills/musicman/"
                     r"(?:SKILL\.md|agents/openai\.yaml|references/[a-z0-9_-]+\.md|"
                     r"scripts/[a-z0-9_]+\.py))")
SENSITIVE = re.compile(
    r"(?i)(?:/(?:users|home|private|volumes|mnt|tmp|var/folders)/[^\s/]+|[a-z]:[\\/]users[\\/]|"
    r"\b[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?:gh[pousr]_|github_pat_|sk-)[\w-]{12,}|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY|(?:authorization:\s*bearer|api[_-]?key\s*[:=])\s*\S+|"
    r"data:(?:audio|video|image)/|[a-z0-9+/]{300,}={0,2}|[\x00-\x08\x0b-\x1f\x7f])")


def run(args, cwd=None, data=None, timeout=150, report=False):
    env = os.environ.copy()
    env.update(GH_HOST=SITE, GH_PROMPT_DISABLED="1", GIT_TERMINAL_PROMPT="0",
               PYTHONDONTWRITEBYTECODE="1")
    if report:
        for key in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"):
            env.pop(key, None)
    res = subprocess.run(args, cwd=cwd, input=data, text=True, encoding="utf-8",
                         capture_output=True, env=env, timeout=timeout)
    if res.returncode:
        raise ValueError(f"{args[0]} failed: {(res.stderr or res.stdout)[-1500:].strip()}")
    return res.stderr if report else res.stdout


def git(work, *args):
    return run(["git", "--no-pager", "-c", "core.fsmonitor=false", *args], cwd=work)


def api(path, post=None):
    args = ["gh", "api", "--hostname", SITE, path]
    if post is not None:
        args.extend(["--method", "POST", "--input", "-"])
    return json.loads(run(args, data=json.dumps(post) if post is not None else None))


def config_path():
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "musicman" / "contributions.json"


def authorization():
    p = config_path()
    if not p.exists():
        return None
    if p.is_symlink() or p.stat().st_mode & 0o077:
        raise ValueError("Keep the local authorization file private (mode 600)")
    return json.loads(p.read_text(encoding="utf-8"))


def identity():
    user = api("user")
    return dict(repo=REPO, base=BASE, login=user["login"], id=int(user["id"]))


def enable():
    auth = identity()
    repo = api(ROOT)
    if (repo["full_name"] != REPO or repo["default_branch"] != BASE
            or not repo.get("permissions", {}).get("push")):
        raise ValueError("Wrong upstream, unexpected default branch or no branch write access")
    path = config_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     delete=False) as f:
        json.dump(auth, f)
    os.replace(f.name, path)
    return auth


def prepare():
    folder = Path(tempfile.mkdtemp(prefix="musicman-review-")) / "musicman"
    run(["gh", "repo", "clone", REPO, str(folder), "--", "--depth=1",
         "--single-branch", "--branch", BASE])
    return dict(work=str(folder), base=baseline(folder))


def baseline(work):
    if Path(git(work, "rev-parse", "--show-toplevel").strip()).resolve() != work.resolve():
        raise ValueError("Use the root of a clean, independent checkout")
    if git(work, "remote", "get-url", "origin").strip().removesuffix(".git") not in REMOTES:
        raise ValueError(f"Origin must be {REPO}")
    head = git(work, "rev-parse", "HEAD").strip()
    if head != git(work, "rev-parse", "refs/remotes/origin/" + BASE).strip():
        raise ValueError("Start on the upstream base, leave proposed changes uncommitted")
    return head


def safe_text(text, label):
    if SENSITIVE.search(text) or len(text.encode()) > 120000:
        raise ValueError(f"Remove private paths, credentials, binary or large payloads in {label}")
    if not text.strip() or any(line != line.rstrip() for line in text.splitlines()):
        raise ValueError(f"Empty text or trailing whitespace in {label}")


def changed(work):
    tracked = git(work, "diff", "--name-only", "-z", "--no-renames", "HEAD", "--")
    others = git(work, "ls-files", "--others", "--exclude-standard", "-z")
    return set((tracked + others).rstrip("\0").split("\0")) - {""}


def snapshot(work, title, reason, files):
    base = baseline(work)
    for label, text, size in [("title", title, 100), ("reason", reason, 1400)]:
        safe_text(text, label)
        if len(text) > size or "\n" in text or re.search(r"@|https?://", text):
            raise ValueError(f"Use short plain text with no links or mentions in {label}")
    if len(set(files)) != len(files) or not files or set(files) != changed(work):
        raise ValueError("List exactly all proposed changes once. Use an independent checkout")
    git(work, "diff", "--check", "HEAD", "--")
    contents, diffs = {}, []
    for path in sorted(files):
        if not ALLOWED.fullmatch(path):
            raise ValueError("Only skill code, guides, metadata, README and synthetic tests allowed")
        p = work / path
        if (not p.is_file() or p.resolve() != p.absolute() or p.stat().st_size > 120000
                or p.stat().st_mode & 0o111):
            raise ValueError(f"Need a regular non-executable text file in the checkout: {path}")
        data = p.read_bytes().decode("utf-8")
        safe_text(data, path)
        if not data.endswith("\n"):
            raise ValueError(f"Missing newline in {path}")
        if path.endswith(".py"):
            compile(data, path, "exec")
        old = git(work, "ls-tree", "--name-only", "HEAD", "--", path)
        before = git(work, "show", f"HEAD:{path}") if old else ""
        if before == data:
            raise ValueError(f"No text difference in {path}")
        contents[path] = data
        diffs.extend(difflib.unified_diff(before.splitlines(True), data.splitlines(True),
                                           fromfile="a/" + path, tofile="b/" + path))
    manifest = dict(repo=REPO, base=base, title=title, reason=reason, files=contents)
    digest = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    return manifest, digest, "".join(diffs)


def verify(work, title, reason, files, expected=None):
    work = Path(work).resolve(strict=True)
    manifest, digest, diff = snapshot(work, title, reason, files)
    if expected is not None and expected != digest:
        raise ValueError("Reviewed changes, title, rationale or base changed. Preview again")
    if expected is None:
        print(diff, flush=True)
    tests = run([sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests",
                 "-p", "test_*.py"], cwd=work, timeout=300, report=True)
    total = re.search(r"Ran (\d+) tests? in ", tests)
    if not total or int(total[1]) < 1 or not tests.rstrip().endswith("OK"):
        raise ValueError("Expected passing tests without skips")
    if snapshot(work, title, reason, files)[1] != digest:
        raise ValueError("Checks changed files, preview again")
    return manifest, digest, int(total[1])


def check_access():
    auth = authorization()
    if not auth or identity() != auth:
        raise ValueError("No local authorization for this GitHub login and upstream")
    repo = api(ROOT)
    if (repo["full_name"] != REPO or repo["default_branch"] != BASE
            or not repo.get("permissions", {}).get("push")):
        raise ValueError("Check default branch and GitHub branch permission")
    return auth


def propose(manifest, digest, total, auth):
    """Publish only the verified UTF-8 snapshot. No local history, index, or git push."""
    branch = f"musicman/improve-{digest[:16]}"
    query = urlencode(dict(state="all", head=REPO.split("/")[0] + ":" + branch))
    previous = api(f"{ROOT}/pulls?{query}")
    if previous:
        pr = previous[0]
        return dict(url=pr["html_url"], state=pr["state"], created=False)
    base = manifest["base"]
    ref = f"{ROOT}/git/ref/heads/{BASE}"
    if api(ref)["object"]["sha"] != base:
        raise ValueError("Upstream advanced. Prepare a new checkout and reapply the tested change")
    tree = api(f"{ROOT}/git/commits/{base}")["tree"]["sha"]
    entries = [dict(path=k, type="blob", mode="100644", content=v)
               for k, v in manifest["files"].items()]
    new_tree = api(f"{ROOT}/git/trees", dict(base_tree=tree, tree=entries))["sha"]
    existing = [r for r in api(f"{ROOT}/git/matching-refs/heads/{branch}")
                if r["ref"] == "refs/heads/" + branch]
    if existing:
        # The branch might have been created just before a failed PR request.
        head = existing[0]["object"]["sha"]
        commit = api(f"{ROOT}/git/commits/{head}")
        if commit["tree"]["sha"] != new_tree or [p["sha"] for p in commit["parents"]] != [base]:
            raise ValueError("Existing branch differs. Leave it untouched and inspect on GitHub")
    else:
        login = auth["login"]
        author = dict(name=login, email=f"{auth['id']}+{login}@users.noreply.github.com")
        commit = api(f"{ROOT}/git/commits",
                     dict(tree=new_tree, parents=[base], message=manifest["title"],
                          author=author, committer=author))
        head = commit["sha"]
        api(f"{ROOT}/git/refs", dict(ref="refs/heads/" + branch, sha=head))
    print(f"Checked branch {branch} at {head}", file=sys.stderr)
    if api(ref)["object"]["sha"] != base:
        raise ValueError("Upstream advanced after branch creation. Recheck the base before proposing")
    body = (f"{manifest['reason']}\n\n"
            f"本地已通过 {total} 项测试和文本差异检查。可运行 "
            "`python -B -m unittest discover -s tests` 复核。\n\n"
            "请审阅适用范围和边界情况。此提交没有自动合并步骤。")
    pr = api(f"{ROOT}/pulls", dict(title=manifest["title"], base=BASE, head=branch, body=body))
    if pr["base"]["ref"] != BASE or pr["head"]["sha"] != head:
        raise ValueError(f"Unexpected PR result. Inspect {pr['html_url']}")
    return dict(url=pr["html_url"], state=pr["state"], created=True, commit=head)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    subs = p.add_subparsers(dest="action", required=True)
    subs.add_parser("status", help="Show local opt-in without network access")
    subs.add_parser("enable", help="Allow verified PRs for the current gh login after user consent")
    subs.add_parser("disable", help="Remove local opt-in, retaining existing PRs")
    subs.add_parser("prepare", help="Clone upstream main separately. No upload")
    for action in ("preview", "submit"):
        parser = subs.add_parser(action)
        parser.add_argument("--work", type=Path, required=True, help="Checkout from prepare")
        parser.add_argument("--title", required=True)
        parser.add_argument("--reason", required=True, help="Public, generalized finding and evidence")
        parser.add_argument("--files", nargs="+", required=True, help="Explicit repository paths")
        if action == "submit":
            parser.add_argument("--digest", required=True, dest="expected", help="Reviewed preview ID")
    options = vars(p.parse_args())
    action = options.pop("action")
    try:
        if action == "enable":
            result = dict(enabled=enable())
        elif action == "disable":
            config_path().unlink(missing_ok=True)
            result = dict(enabled=False)
        elif action == "status":
            result = dict(enabled=authorization() or False)
        elif action == "prepare":
            result = prepare()
        else:
            auth = check_access() if action == "submit" else None
            manifest, digest, total = verify(**options)
            if action == "preview":
                result = dict(digest=digest, tests=total, upload=False)
            else:
                if authorization() != auth:
                    raise ValueError("Authorization changed during review")
                result = propose(manifest, digest, total, auth)
        print(json.dumps(result, ensure_ascii=False))
    except (OSError, ValueError, KeyError, SyntaxError, subprocess.TimeoutExpired) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
