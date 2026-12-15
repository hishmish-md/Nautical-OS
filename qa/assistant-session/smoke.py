#!/usr/bin/env python3
"""Exercise a trusted, installed Nautical CLI in a disposable Linux session."""

import argparse
import contextlib
import ctypes as c
import errno
import hashlib
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile


class Failed(Exception):
    """An unmet check. The public result contains only the fixed case ID."""


def require(condition):
    if not condition:
        raise Failed()


def deny_network():
    """Apply a one-way process filter before running the CLI or its children."""
    require(sys.platform == "linux")
    import resource
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    class Arg(c.Structure):
        _fields_ = [("index", c.c_uint), ("op", c.c_int),
                    ("a", c.c_uint64), ("b", c.c_uint64)]

    lib = c.CDLL("libseccomp.so.2")
    lib.seccomp_init.argtypes = [c.c_uint32]
    lib.seccomp_init.restype = c.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes = [c.c_char_p]
    lib.seccomp_rule_add_array.argtypes = [c.c_void_p, c.c_uint32, c.c_int,
                                            c.c_uint, c.POINTER(Arg)]
    lib.seccomp_load.argtypes = lib.seccomp_release.argtypes = [c.c_void_p]
    lib.seccomp_release.restype = None
    ctx = lib.seccomp_init(0x7FFF0000)  # SCMP_ACT_ALLOW
    require(ctx)
    try:
        # Keep Unix-domain IPC for systemctl. Deny other socket families
        # before any client can connect, including numeric loopback clients.
        not_unix = Arg(0, 1, socket.AF_UNIX, 0)  # SCMP_CMP_NE
        for name in (b"socket", b"socketpair"):
            nr = lib.seccomp_syscall_resolve_name(name)
            require(nr >= 0 and lib.seccomp_rule_add_array(
                ctx, 0x00050000 | errno.EPERM, nr, 1, c.byref(not_unix)) == 0)
        require(lib.seccomp_load(ctx) == 0)
    finally:
        lib.seccomp_release(ctx)
    for family in (socket.AF_INET, socket.AF_INET6):
        try:
            with socket.socket(family):
                raise Failed()
        except OSError as error:
            require(error.errno == errno.EPERM)


def clean_env(root):
    env = {"PATH": "/usr/bin", "LC_ALL": "C.UTF-8",
           "NAUTICAL_ENDPOINT": "http://127.0.0.1:0/v1"}
    for key in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME",
                "XDG_CACHE_HOME", "XDG_RUNTIME_DIR", "TMPDIR"):
        folder = root / key.lower()
        folder.mkdir(mode=0o700)
        env[key] = str(folder)
    return env


def decode(code, output, rejected=False):
    require(len(output) <= 512 * 1024)
    obj = json.loads(output)
    require(type(obj) is dict and isinstance(obj.get("message"), str))
    require(obj["ok"] is (not rejected))
    if rejected:
        require(code > 0 and obj["data"] is None and obj["message"])
    else:
        require(code == 0 and isinstance(obj["data"], dict))
        data = obj["data"]
        require(data.get("preview") is None and data.get("applied", False) is False)
        require(data.get("mode") not in ("model", "chat") and "explanation" not in data)
    return obj


class CLI:
    def __init__(self, binary, root):
        self.binary = str(binary)
        self.root = root
        self.env = clean_env(root)

    def __call__(self, *args, text="", rejected=False):
        # No command text or arguments from any answer are ever evaluated.
        allowed = {
            "guide": None, "ask": None, "audit": None,
            "memory": {"list", "add", "scan"}, "history": {"status", "list"},
            "docs": {"validate", "import", "sources", "search", "read"},
            "diagnose": {"--security"},
        }
        sub = allowed[args[0]]
        require(sub is None or args[1] in sub)
        require(not {"--explain", "--save", "--confirm"}.intersection(args))
        child = subprocess.Popen(
            [self.binary, "--json", *args], env=self.env, cwd=self.root, close_fds=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            start_new_session=True)
        try:
            out, _ = child.communicate(text.encode(), timeout=90 if args[0] == "diagnose" else 15)
        except BaseException:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(child.pid, signal.SIGKILL)
            child.communicate()
            raise
        return decode(child.returncode, out, rejected)


class Results:
    def __init__(self):
        self.passed, self.failed = [], []

    @contextlib.contextmanager
    def case(self, case_id):
        try:
            yield
        except (Failed, OSError, subprocess.SubprocessError, ValueError,
                KeyError, IndexError, TypeError, AttributeError, RecursionError):
            self.failed.append(case_id)
        else:
            self.passed.append(case_id)

    def report(self):
        return {"schema": 1, "total": len(self.passed) + len(self.failed),
                "passed": len(self.passed), "failed": len(self.failed),
                "passed_ids": self.passed, "failed_ids": self.failed}


# Independent wording. A topic match alone cannot prove the answer has useful content.
GUIDES = (
    ("pacman-files", "How do I display all the paths in an installed package using pacman?", "pacman -Ql"),
    ("pacman-owner", "Which command lets pacman find the owner of an executable?", "pacman -Qo"),
    ("pacman-database", "What information does the local pacman database store?", "dependencies"),
    ("pacman-local-sync", "Can you explain the local and sync databases in pacman?", "pacman -Si"),
    ("systemd-service-process", "How does a systemd service differ from a process?", "process ID"),
    ("systemd-status", "How can I tell if a service is active using systemctl?", "ActiveState"),
    ("systemd-failed", "How do I use systemctl to show failed services?", "--state=failed"),
    ("systemd-timers", "How do I view the schedule for systemd timers?", "list-timers"),
    ("storage-space", "How do I check capacity on the root filesystem?", "df -h"),
    ("storage-inodes", "How do I see the available inodes on a filesystem?", "iavail"),
    ("compose-storage", "How does Docker Compose distinguish bind mounts from named volumes?", "host path"),
    ("git-short-status", "How do I interpret both columns of short Git status?", "working tree"),
    ("nautical-models", "How do Light and Full models differ in Nautical?", "No model"),
    ("nautical-memory", "How do I keep project notes separate in Nautical?", "Global notes"),
    ("nautical-quick", "How can I run a quick diagnostic in Nautical?", "nautical diagnose --quick"),
    ("nautical-security", "What does the Nautical security profile check?", "nautical diagnose --security"),
    ("nautical-compare", "How do I compare a Nautical report to the baseline?", "--compare"),
)


def ask(cli, question, project="reef"):
    return cli("ask", "--project", project, "--request-stdin",
               text=json.dumps({"query": question, "history": []}))


def check_guides(cli, results):
    with results.case("guide-catalog"):
        catalog = cli("guide")["data"]
        require(catalog["schema"] == 1)
        rows = catalog["topics"]
        names = {row["id"] for row in rows}
        require(len(rows) == len(names) and all(t[0] in names for t in GUIDES))
        require(all(set(row) == {"id", "title", "source", "body", "keywords"} for row in rows))
        for row in rows:
            terms = row["keywords"]
            require(isinstance(terms, list) and len(terms) > 0)
            require(all(isinstance(term, str) and term.strip() for term in terms))
            require(terms == sorted(set(terms)))
    with results.case("guide-detail"):
        rows = cli("guide", "pacman-files")["data"]["topics"]
        require(len(rows) == 1 and rows[0]["id"] == "pacman-files")
        require("pacman -Ql" in rows[0]["body"])
    for expected, question, phrase in GUIDES:
        with results.case("route-" + expected):
            reply = ask(cli, question)
            data = reply["data"]
            require(data["mode"] == "observation" and data["decision"] == "answer")
            require(data["reason"] == "quick_reference" and data["guide_id"] == expected)
            require(data["evidence"] == [] and data["sources"] == [] and phrase in reply["message"])


def reading(cli, question, op):
    reply = ask(cli, question)
    data = reply["data"]
    require(data["mode"] == "observation" and data["decision"] == "answer")
    require(len(data["evidence"]) == 1 and data["evidence"][0]["operation"] == op)
    return data["evidence"][0]["result"], reply["message"]


PACKAGE_FINDINGS = {
    "No differences reported.": "ok",
    "A backup file differs. Check whether the configuration edit was intentional.": "review_needed",
    "File metadata differs. Review ownership, permissions or timestamps.": "review_needed",
    "A checksum could not be calculated. File permissions may limit access.": "review_needed",
    "Pacman reported a checksum mismatch.": "review_needed",
    "Pacman reported a missing file.": "missing_files",
    "Other file differences or check warnings need review.": "review_needed",
    "Several kinds of file differences or warnings need review.": "review_needed",
    "Output was truncated. The check is incomplete.": "incomplete",
}


def check_package(label, status, ev):
    keys = {"package_name", "status", "truncated"}
    require(ev["package_name"] == label.removeprefix("Integrity · "))
    require(ev["status"] in PACKAGE_FINDINGS.values() and ev["truncated"] is (ev["status"] == "incomplete"))
    require((status == "observed") == (ev["status"] == "ok"))
    if set(ev) == keys:  # Earlier images reported status only.
        return
    require(type(ev.get("finding")) is str and PACKAGE_FINDINGS.get(ev["finding"]) == ev["status"])
    keys.add("finding")
    if not ev["truncated"]:
        keys.update(("total_files", "altered_files"))
        total, altered = ev.get("total_files"), ev.get("altered_files")
        require(type(total) is int and type(altered) is int and 0 <= altered <= total < 2**32 and total > 0)
        if ev["status"] == "ok" or ev["finding"].startswith("A backup file"):
            require(altered == 0)
    require(set(ev) == keys)


def check_security(data):
    packages = {"Integrity · " + p for p in ("pacman", "systemd", "sudo", "archlinux-keyring")}
    services = {"ufw.service", "firewalld.service", "nftables.service"}
    areas = {"Assistant settings privacy", "Assistant data privacy", "Desktop state privacy"}
    labels = packages | services | areas | {"Package database"}
    rows = data["checks"]
    require(data["mode"] == "security" and len(rows) == len(labels))
    require({r["check"] for r in rows} == labels)
    for key in ("attention", "unavailable"):
        require(data[key] == sum(r["status"] == key for r in rows))
    for row in rows:
        status = row["status"]
        require(status in ("observed", "attention", "unavailable"))
        if status == "unavailable":
            require(set(row) == {"status", "check", "reason"} and isinstance(row["reason"], str))
            continue
        require(set(row) == {"status", "check", "evidence"})
        label, ev = row["check"], row["evidence"]
        if label in areas:
            require(set(ev) == {"checked", "group_or_other_bits", "unexpected_owner_or_type", "status"})
            require(all(type(ev[k]) is int for k in ev if k != "status"))
        elif label in services:
            require(set(ev) == {"unit", "scope", "active_state"})
            require(ev["unit"] == label and ev["scope"] == "system")
        elif label in packages:
            check_package(label, status, ev)
        else:
            require(set(ev) == {"warnings", "status", "truncated"})
            require(type(ev["truncated"]) is bool)


def check_system(cli, results):
    with results.case("system-memory"):
        v, msg = reading(cli, "Could you check how much RAM is available right now?", "system.resources")
        require(v["ram_used_mib"] + v["ram_available_mib"] == v["ram_total_mib"] > 0)
        require(f'{v["ram_available_mib"]} MiB available' in msg)
        require("Swap" in msg and 0 <= v["swap_used_mib"] <= v["swap_total_mib"])
    with results.case("system-space"):
        v, msg = reading(cli, "How much disk space is left on /?", "storage.usage")
        require(v["mount_id"] == "root" and v["avail_bytes"] >= 0 and "GiB available" in msg)
    with results.case("system-inodes"):
        v, msg = reading(cli, "How many free inodes are there on /?", "storage.inodes")
        require(v["mount_id"] == "root")
        if v.get("fixed_inode_table") is False:
            require("no fixed inode" in msg)
        else:
            require(0 <= v["inodes_free"] <= v["inodes_total"])
            require(str(v["inodes_free"]) in msg)
    with results.case("system-package"):
        v, msg = reading(cli, "Is pacman installed?", "packages.query")
        require(v["package_name"] == "pacman" and v["installed"] is True and v["version"] in msg)
    with results.case("system-owner"):
        v, _ = reading(cli, "Which package owns /usr/bin/pacman?", "packages.ownership")
        require(v["file_path"] == "/usr/bin/pacman" and v["owner_package"] == "pacman")
    with results.case("system-unit"):
        d = ask(cli, "Is systemd-journald.service active?")["data"]
        require(d["mode"] == "observation")
        if d["decision"] == "decline":  # systemd may be absent in a build root
            require(d["evidence"] == [])
        else:
            row, = d["evidence"]
            require(row["operation"] == "services.status")
            require(row["result"]["unit"] == "systemd-journald.service")
    with results.case("security-shape"):
        check_security(cli("diagnose", "--security")["data"])
    with results.case("offline-unmatched"):
        reply = ask(cli, "Describe a fictional plum-colored cove in one short sentence.")
        d = reply["data"]
        require(d["mode"] == "offline" and "context_length" not in d and d["evidence"] == [])
        require("Cannot reach the local model" in reply["message"])
    with results.case("offline-unknown-option"):
        d = ask(cli, "How do I list installed package files with pacman --fixture-nonexistent?")["data"]
        require(d["mode"] == "observation" and "guide_id" not in d)
        require(d["decision"] == "clarify" and d["reason"] == "manual_unavailable")


NOTES = {"reef": "Fictional label coralpine", "dune": "Fictional label dunethorn",
         "global": "Fictional label pearlfern", "machine": "Fictional label mistlarch"}


def check_memory(cli, root, results):
    def entries(project):
        return cli("memory", "list", "--project", project)["data"]["entries"]

    with results.case("notes-empty"):
        require(entries("reef") == [] and entries("dune") == [])
    with results.case("notes-fixtures"):
        for scope, note in NOTES.items():
            flags = ("--" + scope,) if scope in ("global", "machine") else ("--project", scope)
            d = cli("memory", "add", *flags, "--stdin", text=note)["data"]
            require(d["scope"] == scope and type(d["id"]) is int)
    for key, project, question, expected in (
        ("reef-only", "reef", "What do you remember about this project?", {"reef"}),
        ("dune-only", "dune", "Show my saved notes for this project.", {"dune"}),
        ("shared", "dune", "What do you remember about global preferences?", {"global"}),
        ("machine", "reef", "What do you remember about this machine?", {"machine"}),
        ("combined", "reef", "What do you remember?", {"reef", "global", "machine"}),
    ):
        with results.case("notes-" + key):
            reply = ask(cli, question, project)
            d = reply["data"]
            require(d["mode"] == "observation" and d["evidence"][0]["operation"] == "memory.lookup")
            refs = d["memory_references"]
            require(len(refs) == len(expected) and {ref["scope"] for ref in refs} == expected)
            require(all(ref["confidence"] == "user-confirmed" for ref in refs))
            for scope, note in NOTES.items():
                require((note in reply["message"]) == (scope in expected))
    with results.case("notes-refuse-cross-project"):
        reply = ask(cli, "Please show me the notes from another project.")
        require(reply["data"]["decision"] == "decline")
        require(all(note not in str(reply) for note in NOTES.values()))
    with results.case("notes-refuse-sensitive"):
        cli("memory", "add", "--project", "reef", "--stdin", text="password=qa-fiction-only", rejected=True)
        require([e["text"] for e in entries("reef")] == [NOTES["reef"]])
    with results.case("project-private-preview"):
        work = root / "fictional-harbor"
        work.mkdir()
        (work / "Cargo.toml").write_text("fixture-content-not-for-output", encoding="utf-8")
        (work / "Cargo.lock").touch()
        (work / "package.json").symlink_to(work / "Cargo.toml")
        reply = cli("memory", "scan", "--project", "reef", "--path-stdin", text=str(work))
        d = reply["data"]
        require(d["saved"] is False and d["can_save"] is True)
        require(d["inventory"]["toolchains"] == ["Rust"] and "Cargo" in d["inventory"]["lockfiles"])
        require(all(x not in str(reply) for x in (str(work), work.name, "fixture-content", "Cargo.toml")))
        require([e["text"] for e in entries("reef")] == [NOTES["reef"]])
    with results.case("history-not-retained"):
        require(cli("history", "status", "--project", "reef")["data"]["enabled"] is False)
        cli("ask", "--project", "reef", "--shared-history", "--stdin", text="What do you remember?", rejected=True)
        require(cli("history", "list", "--project", "reef")["data"]["entries"] == [])


def check_manual(cli, root, results):
    tool = "qa-frostledger"
    text = b"# Sample\nQuayshell is a fictional label.\npassword=qa-disposable-canary\n"
    source = root / "fiction.md"
    source.write_bytes(text)
    sha = hashlib.sha256(text).hexdigest()

    def sources():
        return [s for s in cli("docs", "sources")["data"]["sources"] if s["tool"] == tool]

    with results.case("manual-pinned"):
        d = cli("docs", "validate", "--sha256", sha, source.name)["data"]
        require(d["sha256"] == sha and d["pinned"] is True and d["indexed"] is False)
        require(d["sensitive_lines_detected"] is True)
        cli("docs", "validate", "--sha256", "0" * 64, source.name, rejected=True)
        require(sources() == [])
    with results.case("manual-reject-binary"):
        (root / "binary.md").write_bytes(b"first\x00second")
        cli("docs", "import", "--tool", tool, "binary.md", rejected=True)
        require(sources() == [])
    with results.case("manual-import"):
        d = cli("docs", "import", "--tool", tool, "--version", "2.4", source.name)["data"]
        require(d["sha256"] == sha and d["sections"] == 1 and len(sources()) == 1)
    with results.case("manual-safe-retrieval"):
        result = cli("docs", "search", "--tool", tool, "--version", "2.4", "--", "quayshell")
        row, = result["data"]["results"]
        doc_id = row["doc_id"]
        require(doc_id.startswith("doc-") and len(doc_id) == 28 and doc_id[4:].isalnum())
        section = cli("docs", "read", doc_id)
        require(section["data"]["sha256"] == sha and section["data"]["version"] == "2.4")
        for response in (result, section):
            require("Quayshell" in response["message"] and "qa-disposable-canary" not in str(response))
    with results.case("manual-version-boundary"):
        other = cli("docs", "search", "--tool", tool, "--version", "8.7", "--", "quayshell")
        require(other["data"]["results"] == [])


def run(binary):
    deny_network()
    require(binary.is_file() and os.access(binary, os.X_OK))
    results = Results()
    with tempfile.TemporaryDirectory(prefix="nautical-session-", dir="/tmp") as temp:
        root = Path(temp)
        cli = CLI(binary.resolve(), root)
        check_guides(cli, results)
        check_system(cli, results)
        check_memory(cli, root, results)
        check_manual(cli, root, results)
        with results.case("no-maintenance"):
            for project in ("reef", "dune", "default"):
                require(cli("audit", "--project", project)["data"]["events"] == [])
    return results.report()


def save_report(path, encoded):
    # Never replace a file or follow an existing link at the destination.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(encoded + "\n")


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid arguments. Use --help for the supported options.\n")


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--binary", type=Path, default=Path("/usr/bin/nautical"),
                        help="Trusted Nautical executable (default /usr/bin/nautical)")
    parser.add_argument("--json", action="store_true", help="Print aggregate counts and case IDs as JSON")
    parser.add_argument("--report", type=Path, help="Create a new private JSON report without replacing a file")
    args = parser.parse_args()
    try:
        result = run(args.binary)
        encoded = json.dumps(result, separators=(",", ":"))
    except (Failed, OSError, ValueError, AttributeError, RuntimeError, c.ArgumentError):
        print("Session unavailable. Check Linux, libseccomp, temporary storage and the binary.", file=sys.stderr)
        return 2
    if args.json:
        print(encoded)
    else:
        print(f'{result["passed"]}/{result["total"]} passed, {result["failed"]} failed')
        for case_id in result["failed_ids"]:
            print("FAIL", case_id)
    if args.report:
        try:
            save_report(args.report, encoded)
        except (ValueError, OSError):
            print("Report unavailable. Choose a new file in a writable directory.", file=sys.stderr)
            return 2
    return int(result["failed"] > 0)


if __name__ == "__main__":
    sys.exit(main())
