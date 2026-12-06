"""已获准的交付合同、实际运行及独立裁决的验证与投影。"""
from __future__ import annotations

from contextlib import contextmanager
from graphlib import TopologicalSorter
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

from artifact_retention import RetentionError, canonical, decode, encode, safe, sha, typed_sha256
from context_state import inventory_drift_paths


SCHEMAS = Path(__file__).resolve().parent.parent / "schemas"
CONTRACT = "workflow_delivery_v1"
POLICY = "workflow_delivery_policy_v1"
EVIDENCE = "workflow_delivery_evidence_v1"
REVIEW = "workflow_delivery_review_v1"
REVISION_FIELDS = (
    "task_id", "event_key", "contract_sha256", "authority_sha256", "artifact_versions",
    "effective_runs", "original_versions", "candidate_state", "case_states", "run_ids",
)
VERSION_FIELDS = ("artifact_id", "path", "role", "source", "serialization", "raw_sha256", "typed_sha256")
RUN_FIELDS = (
    "event_key", "case_id", "argv", "exit_code", "stdout_sha256", "stderr_sha256", "input_raw_sha256",
)
REVIEW_STATES = {"pass": "accepted", "partial": "partial", "fail": "failed", "bounded_exception": "bounded_exception"}
OPERATIONS = {"prepare", "resume", "revise", "review", "close", "project", "replay", "kb-check"}
KEYED = {"prepare", "revise", "close", "replay"}
WITH_REVIEW = {"review", "close"}
WRITING = {"prepare", "revise", "review", "close"}
CRITICAL = {"authority": "AUTHORITY_SOURCE_DRIFT", "oracle": "ORACLE_SOURCE_DRIFT",
            "dependency": "EXECUTION_DEPENDENCY_DRIFT", "contract": "CONTRACT_SOURCE_DRIFT"}


class DeliveryError(ValueError):
    def __init__(self, fingerprint, detail="", **facts):
        super().__init__(detail)
        self.response = {"verdict": "blocked", "fingerprint": fingerprint, **facts}
        if detail:
            self.response["detail"] = detail


def require(condition, fingerprint, detail=""):
    if not condition:
        raise DeliveryError(fingerprint, detail)


def exact_json(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("重复 JSON 键")
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError("无效 JSON 常量 " + value)

    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid_constant)


def schema(value, version, fingerprint):
    from jsonschema import Draft202012Validator

    validator = Draft202012Validator(exact_json((SCHEMAS / (version + ".schema.json")).read_bytes()))
    error = next(validator.iter_errors(value), None)
    if error is not None:
        field = "/".join(str(part) for part in error.absolute_path)
        raise DeliveryError(fingerprint, field or version)


def shaped(raw, version, fingerprint):
    try:
        value = exact_json(raw)
    except (ValueError, UnicodeError) as exc:
        raise DeliveryError(fingerprint) from exc
    schema(value, version, fingerprint)
    return value


def proof_id(record, fields):
    return sha(canonical({name: record[name] for name in fields}))


def is_sha(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def logical_name(name):
    require(isinstance(name, str) and name and "\x00" not in name, "PATH_OUTSIDE_ROOT", str(name))
    path = Path(name)
    require(not path.is_absolute() and not {"..", ".git"}.intersection(path.parts) and path.as_posix() == name,
            "PATH_OUTSIDE_ROOT", name)
    return name


def governed_path(root, name):
    """Require one in-root, unaliased locator per logical path."""
    logical_name(name)
    try:
        target = safe(root, name)
    except (RetentionError, RuntimeError) as exc:
        raise DeliveryError("PATH_OUTSIDE_ROOT", str(name)) from exc
    require(name == target.relative_to(root).as_posix(), "PATH_OUTSIDE_ROOT", name)
    return target


def raw_file(path, fingerprint):
    try:
        require(path.is_file(), fingerprint, path.name)
        return path.read_bytes()
    except OSError as exc:
        raise DeliveryError(fingerprint, path.name) from exc


def pass_result(**facts):
    return {"verdict": "pass", **facts}


def rebaseline(reason):
    return pass_result(route="rebaseline_required", reason=reason)


@contextmanager
def workspace_lock(root, writing):
    # A directory flock is transient and leaves no on-disk lock artifact.
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX if writing else fcntl.LOCK_SH)
        yield
    finally:
        os.close(fd)


def atomic_index(path, value):
    stage = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.stage-", delete=False) as handle:
            stage = Path(handle.name)
            handle.write(canonical(value) + b"\n")
            handle.flush()
            os.fsync(handle.fileno())
        stage.replace(path)
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if stage is not None:
            stage.unlink(missing_ok=True)


def files_under(directory):
    """Walk visible product surfaces without traversing symlink directories or VCS internals."""
    def fail(error):
        raise error

    for base, directories, files in os.walk(directory, onerror=fail, followlinks=False):
        parent = Path(base)
        directories[:] = sorted(name for name in directories if name != ".git")
        for name in tuple(directories):
            if (parent / name).is_symlink():
                directories.remove(name)
                yield parent / name
        for name in sorted(files):
            if name != ".git":
                yield parent / name


def index_candidate(raw, contract_name):
    try:
        data = exact_json(raw)
    except (ValueError, UnicodeError):
        return None
    if isinstance(data, dict) and data.get("schema_version") == EVIDENCE and data.get("contract_path") == contract_name:
        return data
    return None


def locate_index(root, contract_name, authority_name, hint):
    """Locate a bound index even when the live contract has disappeared or changed."""
    conventional = (Path(contract_name).parent / "delivery-evidence.json").as_posix()
    preferred = dict.fromkeys(path for path in (hint, conventional) if path)
    excluded = {contract_name, authority_name}
    for name in preferred:
        if name in excluded:
            continue
        try:
            path = governed_path(root, name)
        except DeliveryError:
            continue
        if path.is_file():
            data = index_candidate(path.read_bytes(), contract_name)
            if data is not None:
                return path, data
    found = []
    for path in files_under(root):
        name = path.relative_to(root).as_posix()
        if name in preferred or name in excluded or path.is_symlink() or not path.is_file():
            continue
        # The index is canonical JSON and begins with the same key regardless of locator.
        with path.open("rb") as handle:
            prefix = handle.read(14)
            if prefix != b'{"artifacts":{':
                continue
            data = index_candidate(prefix + handle.read(), contract_name)
        if data is not None:
            found.append((path, data))
    require(len(found) <= 1, "EVIDENCE_UNAVAILABLE", "多个索引声明同一合同")
    return found[0] if found else (None, None)


def arguments(request):
    operation = request["operation"]
    require(operation in OPERATIONS and is_sha(request["expected_authority_sha256"]), "INPUT_INVALID")
    key = request["event_key"]
    require((isinstance(key, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", key) is not None)
            if operation in KEYED else key is None, "INPUT_INVALID", "event_key")
    has_review = request["review"] is not None or request["expected_review_sha256"] is not None
    require(has_review == (operation in WITH_REVIEW), "INPUT_INVALID", "review")
    if has_review:
        require(request["review"] is not None and is_sha(request["expected_review_sha256"]), "INPUT_INVALID", "review")
    has_kb_input = request["kb_delta_input"] is not None or request["expected_kb_delta_input_sha256"] is not None
    if has_kb_input:
        require(operation in {"kb-check", "close"} and isinstance(request["kb_delta_input"], str)
                and is_sha(request["expected_kb_delta_input_sha256"]), "KB_DELTA_INPUT_INVALID")
    if operation == "replay":
        require(is_sha(request["expected_candidate_sha256"]), "INPUT_INVALID", "candidate pin")
        require(request["response_detail"] in {None, "summary", "full"}, "INPUT_INVALID", "response detail")
    else:
        require(request["expected_candidate_sha256"] is None and request["response_detail"] is None, "INPUT_INVALID")


def policy_for(raw):
    return shaped(raw, POLICY, "ADOPTION_CONFLICT")


def verify_adoption(contract, policy, authority_name, contract_sha):
    adoption = contract.get("adoption", {})
    require(policy["mode"] == adoption.get("mode") == "delivery_v1" and adoption.get("path") == authority_name
            and policy.get("contract_sha256") == contract_sha
            and policy["task_id"] == contract["task_id"] and policy["producer"] == contract["producer"],
            "ADOPTION_CONFLICT")


SCOPE_ID = "sge:kb-delta-scope"
SCOPE_SCHEMA = "sge_kb_delta_scope_v1"
INPUT_SCHEMA = "sge_kb_delta_input_v1"
COMMIT_ID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
KB_INPUT_ROLES = ("record", "intake", "review")


def kb_environment():
    # Git discovery and Python imports must not follow a caller's overrides.
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("GIT_", "PYTHON"))}
    env.update(PATH=os.defpath, GIT_OPTIONAL_LOCKS="0", GIT_NO_REPLACE_OBJECTS="1",
               GIT_LITERAL_PATHSPECS="1", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               PYTHONDONTWRITEBYTECODE="1")
    return env


def kb_command(argv, root, fingerprint, timeout):
    try:
        return subprocess.run(argv, cwd=root, env=kb_environment(), shell=False,
                              capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        raise DeliveryError(fingerprint, str(exc)) from exc


def kb_json(raw, fingerprint):
    try:
        return exact_json(raw)
    except (ValueError, UnicodeError) as exc:
        raise DeliveryError(fingerprint, "无效的 JSON 数据") from exc


def kb_pin(locator, fingerprint):
    path = Path(locator["path"])
    try:
        require(path.is_absolute() and path.resolve(strict=True).as_posix() == locator["path"],
                fingerprint, locator["path"])
        raw = raw_file(path, fingerprint)
    except (OSError, RuntimeError) as exc:
        raise DeliveryError(fingerprint, locator["path"]) from exc
    require(sha(raw) == locator["sha256"], fingerprint, locator["path"])
    return raw


def kb_names(raw):
    return {os.fsdecode(name) for name in raw.split(b"\0") if name}


def kb_in_scope(path, roots):
    return any(path == root or path.startswith(root + "/") for root in roots)


class KBDelta:
    """Bind and run the project-approved KB Builder against the live candidate."""

    def __init__(self, root, contract, policy, declaration, contract_name, control_paths):
        self.root = root
        self.task = contract["task_id"]
        self.adapter = policy.get("kb_delta")
        # Only declared control files may sit outside the final Git candidate.
        # Contract-local case fixtures are controls only in a dedicated subtree.
        contract_dir = Path(contract_name).parent.as_posix()
        self.control_paths = {contract_name, contract["adoption"]["path"], contract["evidence_index"],
                              *policy["review_paths"]}
        if contract_dir != ".":
            self.control_paths |= {path for path in control_paths if kb_in_scope(path, [contract_dir])}
        require(declaration is not None and declaration["role"] == "contract",
                "KB_DELTA_SCOPE_INVALID", SCOPE_ID)
        self.scope_path = governed_path(root, declaration["path"])
        self.control_paths.add(declaration["path"])
        scope_raw = raw_file(self.scope_path, "KB_DELTA_SCOPE_INVALID")
        self.scope_sha = sha(scope_raw)
        if self.adapter is not None:
            require(self.scope_sha == self.adapter["scope_sha256"], "KB_DELTA_SCOPE_DRIFT",
                    declaration["path"])
        self.scope = shaped(scope_raw, SCOPE_SCHEMA, "KB_DELTA_SCOPE_INVALID")
        self.baseline = self.scope["baseline"]
        self.workspace_paths = sorted(self.scope.get("workspace_paths", []))
        for path in self.workspace_paths:
            require(path != ".", "KB_DELTA_SCOPE_INVALID", path)
            governed_path(root, path)
        require(not any(kb_in_scope(path, self.workspace_paths) for path in self.control_paths
                        if path == contract["evidence_index"] or path in policy["review_paths"]),
                "KB_DELTA_SCOPE_INVALID", "生成的索引和独立裁决不能进入工作树候选")

    def verify_adapter(self):
        require(self.adapter is not None, "KB_DELTA_ADAPTER_NOT_CONFIGURED")
        adapter = self.adapter
        files = [adapter["entrypoint"], adapter["result_schema"], *adapter["dependencies"]]
        names = [ref["path"] for ref in files]
        entry = Path(adapter["entrypoint"]["path"])
        contracts = entry.parent.parent / "references" / "contracts"
        schema_paths = {name: str(contracts / f"kb-delta-{name}-v1.schema.json")
                        for name in (*KB_INPUT_ROLES, "result")}
        require(len(names) == len(set(names)) and adapter["result_schema"]["path"] == schema_paths["result"]
                and all(schema_paths[name] in names for name in KB_INPUT_ROLES),
                "KB_DELTA_ADAPTER_CONFIG_INVALID", "重复依赖或未固定 KB Builder 1.0 实际读取的全部 schema")
        renderer = adapter["render_check"]
        require(Path(renderer[0]).is_absolute() and renderer[1] in
                {ref["path"] for ref in adapter["dependencies"]} and
                adapter["entrypoint"]["path"].endswith(".py") and
                all("\0" not in word for word in renderer), "KB_DELTA_ADAPTER_CONFIG_INVALID",
                "渲染解释器或脚本未定位")
        require(Path(renderer[0]).is_file() and os.access(renderer[0], os.X_OK),
                "KB_DELTA_ADAPTER_UNAVAILABLE", renderer[0])
        result_schema = None
        for ref in files:
            raw = kb_pin(ref, "KB_DELTA_ADAPTER_UNAVAILABLE")
            if ref == adapter["result_schema"]:
                result_schema = raw
        from jsonschema import Draft202012Validator
        from jsonschema.exceptions import SchemaError
        try:
            shape = kb_json(result_schema, "KB_DELTA_ADAPTER_CONFIG_INVALID")
            Draft202012Validator.check_schema(shape)
        except SchemaError as exc:
            raise DeliveryError("KB_DELTA_ADAPTER_CONFIG_INVALID", "KB Builder 结果 schema 不合法") from exc
        # The published result is self-contained. It may not resolve outside resources.
        def local_refs(value):
            if isinstance(value, dict):
                return all((key not in {"$ref", "$dynamicRef"} or isinstance(item, str) and item.startswith("#"))
                           and local_refs(item) for key, item in value.items())
            return not isinstance(value, list) or all(map(local_refs, value))

        require(isinstance(shape, dict) and local_refs(shape), "KB_DELTA_ADAPTER_CONFIG_INVALID",
                "KB Builder 结果 schema 必须自包含")
        return Draft202012Validator(shape)

    def call_adapter(self, args):
        argv = [sys.executable, "-B", "-I", self.adapter["entrypoint"]["path"], *args]
        return argv, kb_command(argv, self.root, "KB_DELTA_ADAPTER_UNAVAILABLE", 240)

    def git(self, *args):
        run = kb_command(["git", "-c", "core.fsmonitor=false", "-C", str(self.root), *args],
                         self.root, "KB_DELTA_SNAPSHOT_INVALID", 60)
        require(run.returncode == 0, "KB_DELTA_SNAPSHOT_INVALID", args[0])
        return run.stdout

    def snapshot(self):
        scope = governed_path(self.root, self.scope_path.relative_to(self.root).as_posix())
        require(sha(raw_file(scope, "KB_DELTA_SCOPE_INVALID")) == self.scope_sha,
                "KB_DELTA_SCOPE_DRIFT", self.scope_path.name)
        require(os.fsdecode(self.git("rev-parse", "--show-toplevel").rstrip(b"\n")) == str(self.root),
                "KB_DELTA_SNAPSHOT_INVALID", "repo 必须是实际 Git 根")
        head = self.git("rev-parse", "--verify", "HEAD^{commit}").decode().strip()
        require(COMMIT_ID.fullmatch(head) and self.git("rev-parse", "--verify", self.baseline + "^{commit}")
                .decode().strip() == self.baseline, "KB_DELTA_SNAPSHOT_INVALID", "Git 基线或 HEAD 无效")
        require(all(entry[:1] == entry[:1].upper() and not entry.startswith(b"S ")
                    for entry in self.git("ls-files", "-v", "-z").split(b"\0")), "KB_DELTA_SNAPSHOT_INVALID",
                "Git 索引包含忽略工作树变化的标志")
        untracked = kb_names(self.git("ls-files", "--others", "--exclude-standard", "-z")) - self.control_paths
        diff_options = ("--no-ext-diff", "--no-textconv", "--ignore-submodules=none",
                        "--no-renames", "--name-only", "-z")
        unstaged = kb_names(self.git("diff", *diff_options, "--"))
        staged = kb_names(self.git("diff", *diff_options, "--cached", "--"))
        committed = kb_names(self.git("diff", *diff_options, self.baseline, head, "--"))
        if self.workspace_paths:
            observed = committed | unstaged | staged | untracked
            require(all(kb_in_scope(path, self.workspace_paths) for path in observed),
                    "KB_DELTA_SNAPSHOT_INVALID", "工作树范围遗漏 Git 变更")
            self.verify_adapter()
            args = ["--repo", str(self.root), "--snapshot", "--baseline", self.baseline]
            for path in self.workspace_paths:
                args.extend(("--workspace-path", path))
            _, run = self.call_adapter(args)
            self.verify_adapter()
            require(run.returncode == 0, "KB_DELTA_SNAPSHOT_INVALID", run.stderr.decode(errors="replace"))
            snap = kb_json(run.stdout, "KB_DELTA_SNAPSHOT_INVALID")
            require(isinstance(snap, dict) and set(snap) ==
                    {"schema_version", "baseline", "candidate", "paths", "changed_paths"} and
                    snap["schema_version"] == self.adapter["version"] and snap["baseline"] == self.baseline and
                    snap["paths"] == self.workspace_paths and isinstance(snap["candidate"], str) and
                    re.fullmatch(r"worktree:[0-9a-f]{64}", snap["candidate"]) and
                    isinstance(snap["changed_paths"], list) and
                    all(isinstance(path, str) and logical_name(path) and kb_in_scope(path, self.workspace_paths)
                        for path in snap["changed_paths"]) and
                    snap["changed_paths"] == sorted(set(snap["changed_paths"])),
                    "KB_DELTA_SNAPSHOT_INVALID", "KB Builder 工作树快照身份无效")
            candidate, paths, mode = snap["candidate"], snap["changed_paths"], "workspace"
        else:
            require(not (unstaged or staged or untracked), "KB_DELTA_SNAPSHOT_INVALID",
                    "提交模式要求干净的已跟踪内容和已声明的控制文件")
            candidate, paths, mode = head, sorted(committed), "commit"
        body = {"mode": mode, "baseline": self.baseline, "candidate": candidate, "head": head,
                "paths": paths, "workspace_paths": self.workspace_paths,
                "impact_domains": sorted(self.scope["impact_domains"])}
        return dict(body, diff_sha256=sha(canonical(body)))

    def run(self, locator, snapshot):
        validator = self.verify_adapter()
        require(locator is not None, "KB_DELTA_INPUT_MISSING")
        raw = kb_pin(locator, "KB_DELTA_INPUT_INVALID")
        inputs = shaped(raw, INPUT_SCHEMA, "KB_DELTA_INPUT_INVALID")
        files = [Path(ref["path"]) for ref in (locator, *(inputs[role] for role in KB_INPUT_ROLES))]
        require(len(files) == len(set(files)) and not any(
                    path in {Path(ref["path"]) for ref in [self.adapter["entrypoint"],
                             self.adapter["result_schema"], *self.adapter["dependencies"]]} for path in files),
                "KB_DELTA_INPUT_INVALID", "原件路径或用途重叠")
        source = {role: kb_pin(inputs[role], "KB_DELTA_INPUT_INVALID") for role in KB_INPUT_ROLES}
        intake = kb_json(source["intake"], "KB_DELTA_INPUT_INVALID")
        require(isinstance(intake, dict) and isinstance(intake.get("workspace_paths"), list) and
                all(isinstance(path, str) for path in intake["workspace_paths"]) and
                sorted(intake["workspace_paths"]) == self.workspace_paths,
                "KB_DELTA_INPUT_INVALID", "待验 intake 与可信工作树范围不同")
        args = ["--repo", str(self.root)]
        for role in KB_INPUT_ROLES:
            args.extend(("--" + role, inputs[role]["path"]))
        args.extend(("--task-key", self.task, "--baseline", self.baseline, "--candidate", snapshot["candidate"],
                     "--intake-sha256", inputs["intake"]["sha256"], "--review-sha256",
                     inputs["review"]["sha256"], "--render-check", *self.adapter["render_check"]))
        argv, process = self.call_adapter(args)
        for role in KB_INPUT_ROLES:
            kb_pin(inputs[role], "KB_DELTA_INPUT_INVALID")
        kb_pin(locator, "KB_DELTA_INPUT_INVALID")
        self.verify_adapter()
        require(self.snapshot() == snapshot, "KB_DELTA_SNAPSHOT_DRIFT")
        require(process.returncode in {0, 1}, "KB_DELTA_ADAPTER_UNAVAILABLE",
                process.stderr.decode(errors="replace"))
        result = kb_json(process.stdout, "KB_DELTA_RESULT_INVALID")
        try:
            shape_ok = validator.is_valid(result)
        except Exception as exc:
            raise DeliveryError("KB_DELTA_RESULT_INVALID", "KB Builder 结果无法校验") from exc
        require(shape_ok and isinstance(result, dict) and
                (result.get("schema_version"), result.get("task_key"), result.get("baseline"), result.get("candidate"))
                == (self.adapter["version"], self.task, self.baseline, snapshot["candidate"]),
                "KB_DELTA_RESULT_INVALID", "任务或快照身份不匹配")
        render = result.get("render_check")
        findings = result.get("findings")
        render_digest = sha(json.dumps(self.adapter["render_check"], sort_keys=True, separators=(",", ":")).encode())
        require(isinstance(render, dict) and render.get("argv_sha256") == render_digest and
                isinstance(findings, list), "KB_DELTA_RESULT_INVALID", "渲染命令或检查发现未绑定")
        for role in KB_INPUT_ROLES:
            observed = result.get(role + "_sha256")
            require(observed == sha(source[role]) or process.returncode == 1 and observed is None,
                    "KB_DELTA_RESULT_INVALID", "原件摘要不匹配：" + role)
        if process.returncode == 1:
            require(result.get("status") == "blocked" and bool(findings) and
                    all(isinstance(finding, dict) and set(finding) == {"code", "message"}
                        and all(isinstance(value, str) and value for value in finding.values()) for finding in findings),
                    "KB_DELTA_RESULT_INVALID")
            raise DeliveryError("KB_DELTA_BLOCKED", kb_delta_result=result)
        require(result.get("status") in {"complete", "no_update"} and not findings and
                render.get("status") == "pass" and render.get("exit_code") == 0 and
                is_sha(render.get("stdout_sha256")) and is_sha(render.get("stderr_sha256")),
                "KB_DELTA_RESULT_INVALID", "状态、发现或渲染结果与退出行为不符")
        return {"snapshot": snapshot, "adapter": self.adapter, "input": locator, "sources": inputs,
                "argv": argv, "exit_code": process.returncode, "stdout_sha256": sha(process.stdout),
                "stderr_sha256": sha(process.stderr), "result": result}


class DeliveryPlan:
    def __init__(self, root, contract, policy, contract_name, authority_name):
        self.root = root
        self.contract = contract
        self.policy = policy
        self.artifacts = {row["artifact_id"]: row for row in contract["artifacts"]}
        self.cases = {row["case_id"]: row for row in contract["cases"]}
        required = contract["completion"]["required_case_ids"]
        require(len(self.artifacts) == len(contract["artifacts"]) and "@delivery-contract" not in self.artifacts,
                "DISPOSITION_CONFLICT", "artifact_id")
        require(len(self.cases) == len(contract["cases"]) and set(required) == self.cases.keys(),
                "INPUT_INVALID", "completion/case IDs")
        self.authority_ids = [aid for aid, row in self.artifacts.items()
                              if row["role"] == "authority" and row["path"] == authority_name]
        require(len(self.authority_ids) == 1, "ADOPTION_CONFLICT", "authority artifact")
        self.authority_id = self.authority_ids[0]
        self.output = contract["evidence_index"]
        review_names = set(policy["review_paths"])
        paths = [name for row in self.artifacts.values() for name in row["allowed_paths"]]
        self.artifact_paths = set(paths)
        for name in self.artifact_paths | review_names | {self.output}:
            governed_path(root, name)
        require(len({contract_name, authority_name, self.output}) == 3 and
                not (review_names | {contract_name, self.output}) & self.artifact_paths and
                not review_names & {contract_name, self.output}, "DISPOSITION_CONFLICT", "path ownership")
        self.approved_sources = {row["path"]: row["sha256"] for row in policy["command_sources"]}
        require(len(self.approved_sources) == len(policy["command_sources"]), "ADOPTION_CONFLICT", "command source paths")
        oracles = {row["path"] for row in self.artifacts.values() if row["role"] == "oracle"}
        for name in self.approved_sources:
            governed_path(root, name)
            require(name in oracles, "ADOPTION_CONFLICT", name)
        for row in self.artifacts.values():
            require(row["path"] in row["allowed_paths"] and row["disposition"] in {"preserve_original", "verified_reference"},
                    "DISPOSITION_CONFLICT", row["artifact_id"])
            if row["role"] in CRITICAL:
                require(row["allowed_paths"] == [row["path"]], "DISPOSITION_CONFLICT", row["artifact_id"])
        for case in self.cases.values():
            observed_inputs = set(case["inputs"])
            require(observed_inputs <= self.artifacts.keys() and set(case["depends_on"]) <= self.cases.keys(),
                    "INPUT_INVALID", case["case_id"])
            require(case["argv"][0] == "{python}" and len(case["argv"]) >= 2 and all("\x00" not in a for a in case["argv"]),
                    "INPUT_INVALID", "argv")
            command_dir = governed_path(root, case["cwd"])
            require(command_dir.is_dir(), "INPUT_INVALID", "cwd")
            executable = governed_path(root, case["argv"][1] if case["cwd"] == "." else f'{case["cwd"]}/{case["argv"][1]}')
            require(not case["argv"][1].startswith(("-", "/")) and
                    executable.relative_to(root).as_posix() in self.approved_sources,
                    "ADOPTION_CONFLICT", "command source")
        self.order = list(TopologicalSorter({cid: row["depends_on"] for cid, row in self.cases.items()}).static_order())
        self.inputs = {}
        for cid in self.order:
            case = self.cases[cid]
            self.inputs[cid] = set(case["inputs"]).union(*(self.inputs[parent] for parent in case["depends_on"]))
        self.consumer_paths = {
            path for values in self.inputs.values() for aid in values for path in self.artifacts[aid]["allowed_paths"]
        }
        self.inventory_roots = [governed_path(root, name) for name in contract["inventory_roots"]]
        require(all(path.is_dir() for path in self.inventory_roots), "INPUT_INVALID", "inventory roots")
        self.excluded = self.artifact_paths | review_names | {contract_name, self.output}
        declaration = self.artifacts.get(SCOPE_ID)
        self.kb_delta = (KBDelta(root, contract, policy, declaration, contract_name, self.excluded)
                         if declaration is not None or "kb_delta" in policy else None)

    def other_inventory(self):
        observed = {}
        for directory in self.inventory_roots:
            for path in files_under(directory):
                name = path.relative_to(self.root).as_posix()
                if name in self.excluded or name in observed:
                    continue
                mode = path.lstat().st_mode
                if stat.S_ISLNK(mode):
                    observed[name] = "symlink:" + sha(os.fsencode(os.readlink(path)))
                elif stat.S_ISREG(mode):
                    observed[name] = f"{mode:o}:" + sha(path.read_bytes())
                else:
                    raise DeliveryError("INPUT_INVALID", name)
        return observed

    def collect(self, previous, authority_raw):
        collected = {}
        for aid, record in self.artifacts.items():
            located = [name for name in record["allowed_paths"] if governed_path(self.root, name).is_file()]
            if not previous:
                require(located == [record["path"]], "INPUT_INVALID", record["path"])
            if len(located) != 1:
                return None, CRITICAL.get(record["role"], "UNREGISTERED_PATH_CHANGE")
            name = located[0]
            raw = authority_raw if aid == self.authority_id else governed_path(self.root, name).read_bytes()
            if name in self.approved_sources and sha(raw) != self.approved_sources[name]:
                require(previous is not None, "ADOPTION_CONFLICT", name)
                return None, "ORACLE_SOURCE_DRIFT"
            try:
                collected[aid] = make_version(aid, name, record["role"], record["source"], record["serialization"], raw)
            except ValueError as exc:
                if previous:
                    return None, CRITICAL.get(record["role"], "IMPACT_UNKNOWN")
                raise DeliveryError("INPUT_INVALID", name) from exc
        return collected, None

    def affected(self, before, observed):
        ids = {aid for aid in observed if proof_id(observed[aid], VERSION_FIELDS) != before[aid]}
        for role, reason in CRITICAL.items():
            if any(self.artifacts[aid]["role"] == role for aid in ids):
                return None, reason
        for aid in ids:
            row = self.artifacts[aid]
            if not row["impact_known"] or not set(row["allowed_paths"]) & self.consumer_paths:
                return None, "IMPACT_UNKNOWN"
        # A retained alias can change without gaining a new semantic role. Use the
        # explicit path overlap to select the consumer of the changed original.
        paths = {observed[aid]["path"] for aid in ids}
        observed_consumers = {aid for aid, row in observed.items() if row["path"] in paths}
        return {cid for cid, inputs in self.inputs.items() if inputs & (ids | observed_consumers)}, None

    def route(self, selected):
        # A reader can be part of a behavior computation via an upstream dependency.
        return ("reader_only" if all(self.artifacts[aid]["role"] == "reader"
                                     for cid in selected for aid in self.inputs[cid]) else "behavior")


def make_version(artifact_id, name, role, source, serialization, raw):
    return {
        "artifact_id": artifact_id, "path": name, "role": role, "source": source, "serialization": serialization,
        "raw_sha256": sha(raw), "typed_sha256": typed_sha256(raw, serialization, exact_json),
        "storage": {"kind": "inline", "raw_base64": encode(raw)},
    }


def read_storage(root, storage, *, live=None):
    try:
        if storage["kind"] == "inline":
            return decode(storage["raw_base64"])
        if storage["kind"] == "path":
            path = governed_path(root, storage["path"])
            require(path != live, "EVIDENCE_UNAVAILABLE", "原件存储指向工作副本")
            return raw_file(path, "EVIDENCE_UNAVAILABLE")
    except (DeliveryError, ValueError, KeyError, TypeError) as exc:
        raise DeliveryError("EVIDENCE_UNAVAILABLE", "原件保全不可重读") from exc
    raise DeliveryError("EVIDENCE_UNAVAILABLE", "原件保全格式无效")


def verified_version(root, index, version_id, cache, *, immutable=False):
    version = index["artifacts"][version_id]
    live = root / logical_name(version["path"])
    require(proof_id(version, VERSION_FIELDS) == version_id, "EVIDENCE_UNAVAILABLE", "版本身份")
    store = version["storage"]
    if immutable and store["kind"] == "path":
        require(governed_path(root, store["path"]) != live, "EVIDENCE_UNAVAILABLE", "历史原件必须独立保全")
    if version_id not in cache:
        raw = read_storage(root, store, live=live if immutable else None)
        require(version["raw_sha256"] == sha(raw) and
                version["typed_sha256"] == typed_sha256(raw, version["serialization"], exact_json),
                "EVIDENCE_UNAVAILABLE", version["path"])
        cache[version_id] = raw
    return version, cache[version_id]


def verify_commitment(event, expected):
    fields = REVISION_FIELDS + (("kb_snapshot",) if "kb_snapshot" in event else ())
    require(proof_id(event, fields) == event["candidate_id"] == expected,
            "HISTORICAL_CANDIDATE_MISMATCH")


def verified_history(root, index, event, contract_path, authority_path, evidence_name):
    cache = {}
    require(event["task_id"] == index["task_id"], "EVIDENCE_UNAVAILABLE", "task")
    origins = event["original_versions"]
    original, contract_raw = verified_version(root, index, origins["contract"], cache, immutable=True)
    authority, authority_raw = verified_version(root, index, origins["authority"], cache, immutable=True)
    require(original["artifact_id"] == "@delivery-contract" and original["role"] == "contract" and
            original["path"] == contract_path and authority["role"] == "authority" and authority["path"] == authority_path
            and event["artifact_versions"].get(authority["artifact_id"]) == origins["authority"]
            and sha(contract_raw) == event["contract_sha256"] and sha(authority_raw) == event["authority_sha256"],
            "EVIDENCE_UNAVAILABLE", "历史合同及权限身份")
    contract = shaped(contract_raw, CONTRACT, "EVIDENCE_UNAVAILABLE")
    policy = shaped(authority_raw, POLICY, "EVIDENCE_UNAVAILABLE")
    try:
        verify_adoption(contract, policy, authority_path, event["contract_sha256"])
    except DeliveryError as exc:
        raise DeliveryError("EVIDENCE_UNAVAILABLE", "历史采纳不一致") from exc
    require(contract["task_id"] == event["task_id"] and contract["evidence_index"] == evidence_name,
            "EVIDENCE_UNAVAILABLE", "索引归属")
    declarations = {item["artifact_id"]: item for item in contract["artifacts"]}
    require(event["artifact_versions"].keys() == declarations.keys(), "EVIDENCE_UNAVAILABLE", "输入覆盖")
    resolved = {}
    for aid, version_id in event["artifact_versions"].items():
        artifact, _ = verified_version(root, index, version_id, cache, immutable=True)
        declaration = declarations[aid]
        require(aid == artifact["artifact_id"] and artifact["path"] in declaration["allowed_paths"] and
                all(declaration[field] == artifact[field] for field in ("role", "source", "serialization")),
                "EVIDENCE_UNAVAILABLE", aid)
        resolved[aid] = artifact
    verify_runs(index, event, contract, resolved)
    return resolved


def checked_run(index, run_id):
    row = index["runs"][run_id]
    require(row["run_id"] == run_id == proof_id(row, RUN_FIELDS), "EVIDENCE_UNAVAILABLE", "运行身份")
    for stream in ("stdout", "stderr"):
        value = row[stream]
        if stream + "_raw_base64" in row:
            raw = decode(row[stream + "_raw_base64"])
            require(raw.decode("utf-8", "replace") == value, "EVIDENCE_UNAVAILABLE", stream)
        else:
            raw = value.encode("utf-8")
        require(sha(raw) == row[stream + "_sha256"], "EVIDENCE_UNAVAILABLE", stream)
    return row


def verify_runs(index, event, contract, artifacts):
    cases = {row["case_id"]: row for row in contract["cases"]}
    ordered = TopologicalSorter({cid: case["depends_on"] for cid, case in cases.items()}).static_order()
    inputs = {}
    effective = event["effective_runs"]
    states = event["case_states"]
    outcomes = {cid: checked_run(index, rid) for cid, rid in effective.items()}
    actual = {}
    for rid in event["run_ids"]:
        row = checked_run(index, rid)
        cid = row["case_id"]
        require(cid not in actual and row["event_key"] == event["event_key"]
                and row["candidate_id"] == event["candidate_id"], "EVIDENCE_UNAVAILABLE", "当次运行绑定")
        actual[cid] = row
    require(states.keys() == cases.keys() and effective.keys() <= cases.keys() and actual.keys() <= cases.keys(),
            "EVIDENCE_UNAVAILABLE", "案例覆盖")
    event_by_key = {}
    for item in index["events"]:
        if item is event:
            break
        event_by_key[item["event_key"]] = item
    for cid in ordered:
        case = cases[cid]
        inputs[cid] = set(case["inputs"]).union(*(inputs[dep] for dep in case["depends_on"]))
        state = states[cid]
        run = outcomes.get(cid)
        dispatch = actual.get(cid)
        upstream_ok = set(case["depends_on"]) <= effective.keys()
        if state == "not_run_upstream_failed":
            require(not upstream_ok and run is None and dispatch is None, "EVIDENCE_UNAVAILABLE", cid)
            continue
        require(upstream_ok, "EVIDENCE_UNAVAILABLE", cid)
        selected = dispatch if state in {"executed_pass", "executed_fail"} else run
        require(selected is not None and selected["case_id"] == cid and selected["argv"][1:] == case["argv"][1:]
                and selected["input_raw_sha256"] == {aid: artifacts[aid]["raw_sha256"] for aid in inputs[cid]},
                "EVIDENCE_UNAVAILABLE", cid)
        passed = selected["exit_code"] == case["expected_exit"]
        if state == "executed_fail":
            require(not passed and run is None, "EVIDENCE_UNAVAILABLE", cid)
        elif state == "executed_pass":
            require(passed and run == dispatch, "EVIDENCE_UNAVAILABLE", cid)
        else:
            require(state == "reused" and passed and dispatch is None, "EVIDENCE_UNAVAILABLE", cid)
            owner = event_by_key.get(run["event_key"])
            require(owner is not None and run["run_id"] in owner["run_ids"] and
                    run["candidate_id"] == owner["candidate_id"] == proof_id(owner, REVISION_FIELDS) and
                    owner["case_states"].get(cid) == "executed_pass" and
                    owner["effective_runs"].get(cid) == run["run_id"] and
                    owner["contract_sha256"] == event["contract_sha256"] and
                    owner["authority_sha256"] == event["authority_sha256"], "EVIDENCE_UNAVAILABLE", cid)
            for aid in inputs[cid]:
                require(owner["artifact_versions"].get(aid) == event["artifact_versions"].get(aid),
                        "EVIDENCE_UNAVAILABLE", "复用输入版本")
    expected_state = "ready_for_review" if len(effective) == len(cases) else "execution_failed"
    require(event["candidate_state"] == expected_state and
            (expected_state != "execution_failed" or "executed_fail" in states.values()), "EVIDENCE_UNAVAILABLE", "候选状态")


def bound_review(root, plan, event, review_name, expected_sha):
    raw = raw_file(governed_path(root, review_name), "REVIEW_SOURCE_DRIFT")
    require(sha(raw) == expected_sha, "REVIEW_SOURCE_DRIFT", review_name)
    original = shaped(raw, REVIEW, "INPUT_INVALID")
    require(original["reviewer"] != plan.policy["producer"] and original["reviewer"] != original["producer"],
            "REVIEW_NOT_INDEPENDENT")
    require(original["reviewer"] in plan.policy["reviewers"] and review_name in plan.policy["review_paths"]
            and original["producer"] == plan.policy["producer"], "REVIEW_NOT_AUTHORIZED")
    require(original["task_id"] == plan.contract["task_id"] and original["candidate_id"] == event["candidate_id"]
            and original["contract_sha256"] == event["contract_sha256"], "REVIEW_CANDIDATE_MISMATCH")
    require(set(original["run_ids"]) == set(event["effective_runs"].values()), "REVIEW_RUN_MISMATCH")
    # In the v1 review format, case_ids names the reviewed acceptance criteria.
    # The actual executable cases are bound through the candidate and its run IDs.
    require(set(original["case_ids"]) == set(plan.contract["acceptance_criteria_ids"]), "REVIEW_AC_MISMATCH")
    bindings = original["bindings"]
    require(len({row["path"] for row in bindings}) == len(bindings), "INPUT_INVALID", "review bindings")
    for binding in bindings:
        source = raw_file(governed_path(root, binding["path"]), "REVIEW_SOURCE_DRIFT")
        try:
            digest = typed_sha256(source, binding["serialization"], exact_json)
        except ValueError as exc:
            raise DeliveryError("REVIEW_SOURCE_DRIFT", binding["path"]) from exc
        require(digest == binding["sha256"], "REVIEW_SOURCE_DRIFT", binding["path"])
    record = {"path": review_name, "sha256": expected_sha, "storage": {"kind": "inline", "raw_base64": encode(raw)}}
    return record, REVIEW_STATES[original["verdict"]], original.get("kb_delta_sha256")


def review_current(root, index, plan, event):
    if "review" not in index or event["candidate_state"] == "execution_failed":
        return "unobserved", None
    stored = index["review"]
    record, state, kb_pin = bound_review(root, plan, event, stored["path"], stored["sha256"])
    raw = read_storage(root, stored["storage"], live=governed_path(root, stored["path"]))
    require(sha(raw) == record["sha256"], "EVIDENCE_UNAVAILABLE", "裁决原件")
    return state, kb_pin


def archive_review(index):
    if "review" in index:
        record = index.pop("review")
        identity = proof_id(record, ("path", "sha256"))
        index.setdefault("review_history", {})[identity] = record


def archive_closure(index):
    if "closure" in index:
        index.setdefault("closure_history", {})[index.pop("closure_key")] = index.pop("closure")


def current_event(index):
    return index["events"][-1] if index else None


def closure_payload(event, review, kb_delta):
    payload = {
        "task_id": event["task_id"], "contract_sha256": event["contract_sha256"],
        "candidate_id": event["candidate_id"], "review_sha256": review["sha256"],
        "effective_runs": event["effective_runs"],
    }
    if kb_delta is not None:
        payload["kb_delta"] = kb_delta
    return payload


def kb_execution(plan, event, ref):
    if plan.kb_delta is None:
        require(ref is None, "KB_DELTA_NOT_ADOPTED")
        return {}
    evidence = plan.kb_delta.run(ref, event["kb_snapshot"])
    return {"kb_delta": evidence, "kb_delta_sha256": sha(canonical(evidence))}


def verify_kb_delivery_inputs(plan, event, index, index_path, contract_name, observed_index):
    if plan.kb_delta is None:
        return
    require(sha(index_path.read_bytes()) == observed_index
            and sha(governed_path(plan.root, contract_name).read_bytes()) == event["contract_sha256"],
            "KB_DELTA_CURRENT_INPUT_DRIFT")
    row = plan.artifacts[plan.authority_id]
    authority = raw_file(governed_path(plan.root, row["path"]), "KB_DELTA_CURRENT_INPUT_DRIFT")
    versions, reason = plan.collect(event, authority)
    require(not reason and event["artifact_versions"] ==
            {aid: proof_id(version, VERSION_FIELDS) for aid, version in versions.items()}
            and not inventory_drift_paths(index["baseline_inventory"], plan.other_inventory()),
            "KB_DELTA_CURRENT_INPUT_DRIFT")


def review_action(request, root, index_path, index, plan, event):
    require(event["candidate_state"] != "execution_failed", "CURRENT_RUN_FAILED")
    operation = request["operation"]
    observed_index = sha(canonical(index) + b"\n") if plan.kb_delta is not None else None
    ref = None
    if request["kb_delta_input"] is not None:
        ref = {"path": request["kb_delta_input"], "sha256": request["expected_kb_delta_input_sha256"]}
    if operation == "kb-check":
        require(plan.kb_delta is not None, "KB_DELTA_NOT_ADOPTED")
        proof = kb_execution(plan, event, ref)
        verify_kb_delivery_inputs(plan, event, index, index_path, request["contract"], observed_index)
        return pass_result(candidate_id=event["candidate_id"], **proof)
    if operation == "project":
        require("closure" in index and "review" in index, "CLOSURE_UNAVAILABLE")
        state, review_pin = review_current(root, index, plan, event)
        require(state == "accepted", "REVIEW_NOT_PASSING")
        stored_kb = index["closure"]["payload"].get("kb_delta")
        require((stored_kb is not None) == (plan.kb_delta is not None), "EVIDENCE_UNAVAILABLE")
        proof = kb_execution(plan, event, stored_kb["input"] if stored_kb is not None else None)
        if plan.kb_delta is not None:
            verify_kb_delivery_inputs(plan, event, index, index_path, request["contract"], observed_index)
            require(review_current(root, index, plan, event) == (state, review_pin), "REVIEW_SOURCE_DRIFT")
        require(proof.get("kb_delta_sha256") == review_pin, "KB_DELTA_REVIEW_MISMATCH")
        payload = closure_payload(event, index["review"], proof.get("kb_delta"))
        require(index["closure"] == {"payload": payload, "sha256": sha(canonical(payload))}, "EVIDENCE_UNAVAILABLE")
        if proof:
            proof.update(candidate_id=event["candidate_id"], review_sha256=index["review"]["sha256"],
                         evidence_index_sha256=observed_index)
        return pass_result(closure_sha256=index["closure"]["sha256"], **proof, projection={
            "task_id": event["task_id"], "terminal": "closed", "evidence_index": plan.output,
            "review_path": index["review"]["path"], "case_states": dict.fromkeys(plan.cases, "passed"),
        })

    record, state, review_pin = bound_review(root, plan, event, request["review"], request["expected_review_sha256"])
    if operation == "review":
        if index.get("review") != record:
            archive_closure(index)
            archive_review(index)
            index["review"] = record
            atomic_index(index_path, index)
        return pass_result(review_state=state)

    if state != "accepted":
        raise DeliveryError("REVIEW_NOT_PASSING", reason={
            "partial": "REVIEW_PARTIAL", "failed": "REVIEW_FAILED", "bounded_exception": "REVIEW_BOUNDED_EXCEPTION",
        }[state])
    proof = kb_execution(plan, event, ref)
    require(proof.get("kb_delta_sha256") == review_pin, "KB_DELTA_REVIEW_MISMATCH")
    if plan.kb_delta is not None:
        verify_kb_delivery_inputs(plan, event, index, index_path, request["contract"], observed_index)
        verified_record, _, _ = bound_review(root, plan, event, request["review"], request["expected_review_sha256"])
        require(verified_record == record, "REVIEW_SOURCE_DRIFT")
    key = request["event_key"]
    payload = closure_payload(event, record, proof.get("kb_delta"))
    closure = {"payload": payload, "sha256": sha(canonical(payload))}
    require(not any(row["event_key"] == key for row in index["events"]), "EVENT_INPUT_CONFLICT")
    require(key not in index.get("closure_history", {}), "EVENT_INPUT_CONFLICT")
    if index.get("closure_key") == key:
        require(index["closure"] == closure and index["review"] == record, "EVENT_INPUT_CONFLICT")
        return pass_result(terminal="closed", closure_sha256=closure["sha256"])

    # A successful close always has a durable key. A retry may not invent an alias.
    require(index.get("closure") != closure and
            all(previous != closure for previous in index.get("closure_history", {}).values()),
            "EVENT_INPUT_CONFLICT")
    archive_closure(index)
    if index.get("review") != record:
        archive_review(index)
        index["review"] = record
    index["closure"] = closure
    index["closure_key"] = key
    atomic_index(index_path, index)
    return pass_result(terminal="closed", closure_sha256=closure["sha256"])


def new_index(contract_name, authority_name, task_id, inventory):
    return {
        "schema_version": EVIDENCE, "task_id": task_id, "contract_path": contract_name,
        "authority_path": authority_name, "baseline_inventory": inventory,
        "artifacts": {}, "runs": {}, "events": [],
    }


def dispatch(plan, case_id, key, versions):
    case = plan.cases[case_id]
    argv = [sys.executable, *case["argv"][1:]]
    result = subprocess.run(
        [argv[0], "-B", *argv[1:]], cwd=governed_path(plan.root, case["cwd"]),
        shell=False, capture_output=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    row = {
        "event_key": key, "case_id": case_id, "argv": argv, "exit_code": result.returncode,
        "input_raw_sha256": {aid: versions[aid]["raw_sha256"] for aid in plan.inputs[case_id]},
    }
    for name in ("stdout", "stderr"):
        raw = getattr(result, name)
        row[name + "_sha256"] = sha(raw)
        try:
            row[name] = raw.decode("utf-8")
        except UnicodeDecodeError:
            row[name] = raw.decode("utf-8", "replace")
            row[name + "_raw_base64"] = encode(raw)
    row["run_id"] = proof_id(row, RUN_FIELDS)
    return row


def result_for(event, route, selected):
    facts = {
        "candidate_id": event["candidate_id"], "case_ids": selected, "run_ids": event["run_ids"],
        "effective_run_ids": list(event["effective_runs"].values()),
    }
    if "kb_snapshot" in event:
        facts["kb_snapshot"] = event["kb_snapshot"]
    if event["candidate_state"] == "execution_failed":
        raise DeliveryError("CASE_FAILED", candidate_state=event["candidate_state"], case_states=event["case_states"], **facts)
    return pass_result(route=route, **facts)


def verify_execution_inputs(plan, index, versions, contract_version, attempted):
    expected = [contract_version, *versions.values()]
    try:
        drift = any(sha(governed_path(plan.root, row["path"]).read_bytes()) != row["raw_sha256"]
                    for row in expected)
        drift = drift or any(
            sum(governed_path(plan.root, name).is_file() for name in row["allowed_paths"]) != 1
            for row in plan.artifacts.values()
        )
        drift = drift or bool(inventory_drift_paths(index["baseline_inventory"], plan.other_inventory()))
    except (DeliveryError, OSError):
        drift = True
    if drift:
        raise DeliveryError("EXECUTION_INPUT_RACE", attempted_case_ids=[run["case_id"] for run in attempted])


def record_revision(plan, index, index_path, previous, versions, contract_version, key, selected, route, kb_snapshot):
    states = {}
    effective = {}
    runs = []
    prior_runs = previous["effective_runs"] if previous else {}
    for cid in plan.order:
        case = plan.cases[cid]
        if not set(case["depends_on"]) <= effective.keys():
            states[cid] = "not_run_upstream_failed"
            continue
        if cid not in selected:
            effective[cid] = prior_runs[cid]
            states[cid] = "reused"
            continue
        verify_execution_inputs(plan, index, versions, contract_version, runs)
        run = dispatch(plan, cid, key, versions)
        runs.append(run)
        if run["exit_code"] == case["expected_exit"]:
            effective[cid] = run["run_id"]
            states[cid] = "executed_pass"
        else:
            states[cid] = "executed_fail"
    verify_execution_inputs(plan, index, versions, contract_version, runs)
    version_ids = {aid: proof_id(row, VERSION_FIELDS) for aid, row in versions.items()}
    original_id = proof_id(contract_version, VERSION_FIELDS)
    event = {
        "event_key": key, "task_id": plan.contract["task_id"], "artifact_versions": version_ids,
        "contract_sha256": contract_version["raw_sha256"], "authority_sha256": versions[plan.authority_id]["raw_sha256"],
        "original_versions": {"contract": original_id, "authority": version_ids[plan.authority_id]},
        "effective_runs": effective, "case_states": states, "run_ids": [run["run_id"] for run in runs],
        "candidate_state": "ready_for_review" if len(effective) == len(plan.cases) else "execution_failed",
    }
    fields = REVISION_FIELDS
    if kb_snapshot is not None:
        require(plan.kb_delta.snapshot() == kb_snapshot, "KB_DELTA_SNAPSHOT_DRIFT")
        event["kb_snapshot"] = kb_snapshot
        fields += ("kb_snapshot",)
    event["candidate_id"] = proof_id(event, fields)
    archive_closure(index)
    archive_review(index)
    for aid, version_id in version_ids.items():
        index["artifacts"].setdefault(version_id, versions[aid])
    index["artifacts"].setdefault(original_id, contract_version)
    index["events"].append(event)
    for run in runs:
        index["runs"][run["run_id"]] = dict(run, candidate_id=event["candidate_id"])
    atomic_index(index_path, index)
    return result_for(event, route, [run["case_id"] for run in runs])


def validate_index(index):
    schema(index, EVIDENCE, "EVIDENCE_UNAVAILABLE")
    keys = [event["event_key"] for event in index["events"]]
    require(len(set(keys)) == len(keys), "EVIDENCE_UNAVAILABLE", "事件键冲突")


def observed_change(plan, index, previous, versions):
    names = inventory_drift_paths(index["baseline_inventory"], plan.other_inventory())
    if names:
        return None, "UNREGISTERED_PATH_CHANGE"
    return plan.affected(previous["artifact_versions"], versions)


def current_operation(request, root, contract_name, authority_name):
    operation = request["operation"]
    contract_file = governed_path(root, contract_name)
    contract_raw = contract_file.read_bytes() if contract_file.is_file() else None
    hint = None
    if contract_raw is not None:
        try:
            candidate = exact_json(contract_raw)
            if isinstance(candidate, dict) and isinstance(candidate.get("evidence_index"), str):
                hint = candidate["evidence_index"]
        except ValueError:
            pass
    index_path, index = locate_index(root, contract_name, authority_name, hint)
    previous = current_event(index)
    supplied_authority = request["expected_authority_sha256"]
    authority_file = governed_path(root, authority_name)
    authority_raw = authority_file.read_bytes() if authority_file.is_file() else None
    authority_sha = sha(authority_raw) if authority_raw is not None else None
    if authority_sha != supplied_authority or (previous is not None and previous["authority_sha256"] != authority_sha):
        if previous is not None:
            return rebaseline("AUTHORITY_SOURCE_DRIFT")
        raise DeliveryError("AUTHORITY_SOURCE_DRIFT", authority_name)
    if previous is not None and (contract_raw is None or previous["contract_sha256"] != sha(contract_raw)):
        return rebaseline("CONTRACT_SOURCE_DRIFT")
    require(contract_raw is not None, "INPUT_INVALID", contract_name)
    policy = policy_for(authority_raw)
    contract = shaped(contract_raw, CONTRACT, "INPUT_INVALID")
    contract_sha = sha(contract_raw)
    verify_adoption(contract, policy, authority_name, contract_sha)
    plan = DeliveryPlan(root, contract, policy, contract_name, authority_name)
    expected_output = governed_path(root, plan.output)
    require(expected_output.parent.is_dir(), "INPUT_INVALID", "evidence_index parent")
    if previous is not None:
        validate_index(index)
        require(index_path == expected_output and index["authority_path"] == authority_name, "EVIDENCE_UNAVAILABLE")
        verify_commitment(previous, previous["candidate_id"])
        verified_history(root, index, previous, contract_name, authority_name, plan.output)
    else:
        require(index is None and not expected_output.exists(), "EVIDENCE_UNAVAILABLE", plan.output)

    versions, reason = plan.collect(previous, authority_raw)
    if reason:
        return rebaseline(reason)
    kb_snapshot = plan.kb_delta.snapshot() if plan.kb_delta is not None else None
    if previous is None:
        if operation in {"resume", "revise"}:
            return pass_result(route="not_started", review_state="unobserved")
        require(operation == "prepare", "EVIDENCE_UNAVAILABLE", "首次执行必须是 prepare")
        original = make_version("@delivery-contract", contract_name, "contract", "project", "canonical_json", contract_raw)
        index = new_index(contract_name, authority_name, contract["task_id"], plan.other_inventory())
        return record_revision(plan, index, expected_output, None, versions, original, request["event_key"],
                               plan.cases.keys(), "new_adopted", kb_snapshot)

    # Immutable keys are checked before normal impact routing. A key bound to an
    # earlier event cannot append or turn that past result into the current one.
    kb_changed = previous.get("kb_snapshot") != kb_snapshot
    if operation in {"prepare", "revise"}:
        key = request["event_key"]
        require(key != index.get("closure_key") and key not in index.get("closure_history", {}), "EVENT_INPUT_CONFLICT")
        existing = next((row for row in index["events"] if row["event_key"] == key), None)
        if existing is not None:
            require(existing is previous and not kb_changed and existing["artifact_versions"] ==
                    {aid: proof_id(row, VERSION_FIELDS) for aid, row in versions.items()}, "EVENT_INPUT_CONFLICT")
    if kb_changed and operation in {"review", "close", "project", "kb-check"}:
        raise DeliveryError("KB_DELTA_SNAPSHOT_DRIFT")
    selected, reason = observed_change(plan, index, previous, versions)
    if reason:
        return rebaseline(reason)

    if kb_changed:
        selected = set(plan.cases)
    if operation == "resume":
        if not selected and previous["candidate_state"] == "execution_failed":
            return pass_result(route="execution_failed", candidate_id=previous["candidate_id"],
                               case_states=previous["case_states"], review_state="unobserved")
        return pass_result(route=plan.route(selected) if selected else "unchanged",
                           review_state="unobserved" if selected else review_current(root, index, plan, previous)[0])
    if operation in {"review", "close", "project", "kb-check"}:
        if previous["candidate_state"] == "execution_failed":
            raise DeliveryError("CURRENT_RUN_FAILED")
        if selected:
            return rebaseline("CURRENT_INPUT_DRIFT")
        return review_action(request, root, index_path, index, plan, previous)
    if not selected:
        if previous["candidate_state"] == "execution_failed":
            return result_for(previous, "unchanged", [])
        return pass_result(route="unchanged", candidate_id=previous["candidate_id"], case_ids=[], run_ids=[],
                           effective_run_ids=list(previous["effective_runs"].values()))
    require(operation == "revise", "EVENT_INPUT_CONFLICT", "已采纳的变化使用 revise")
    rerun = selected | (plan.cases.keys() - previous["effective_runs"].keys())
    original = index["artifacts"][previous["original_versions"]["contract"]]
    return record_revision(plan, index, index_path, previous, versions, original, request["event_key"],
                           rerun, plan.route(rerun), kb_snapshot)


def replay(request, root, contract_path, authority_path):
    index_path, index = locate_index(root, contract_path, authority_path, None)
    require(index is not None, "EVIDENCE_UNAVAILABLE")
    matches = [row for row in index["events"] if row["event_key"] == request["event_key"]]
    require(len(matches) == 1, "HISTORICAL_CANDIDATE_MISMATCH")
    event = matches[0]
    verify_commitment(event, request["expected_candidate_sha256"])
    require(event["authority_sha256"] == request["expected_authority_sha256"] and index["authority_path"] == authority_path,
            "HISTORICAL_AUTHORITY_MISMATCH")
    validate_index(index)
    resolved = verified_history(root, index, event, contract_path, authority_path, index_path.relative_to(root).as_posix())
    columns = ("artifact_id", "path", "role", "source", "raw_sha256", "typed_sha256")
    rows = [{name: resolved[aid][name] for name in columns} for aid in sorted(resolved)]
    response = pass_result(historical=True, candidate_id=event["candidate_id"], candidate_state=event["candidate_state"],
                           reference_count=len(rows), artifacts_sha256=sha(canonical(rows)))
    if request["response_detail"] == "full":
        response.update(artifacts=rows, run_ids=sorted(set(event["run_ids"]) | set(event["effective_runs"].values())))
    return response


def execute(request):
    request = dict.fromkeys(("event_key", "review", "expected_review_sha256",
                             "expected_candidate_sha256", "response_detail",
                             "kb_delta_input", "expected_kb_delta_input_sha256")) | request
    try:
        arguments(request)
        root = Path(request["repo"])
        require(root.is_absolute() and root.is_dir(), "INPUT_INVALID", "repo")
        root = root.resolve(strict=True)
        contract_name = request["contract"]
        authority_name = request["authority"]
        logical_name(contract_name)
        logical_name(authority_name)
        if request["review"] is not None:
            governed_path(root, request["review"])
        operation = request["operation"]
        with workspace_lock(root, operation in WRITING):
            if operation == "replay":
                return replay(request, root, contract_name, authority_name)
            return current_operation(request, root, contract_name, authority_name)
    except DeliveryError as exc:
        return exc.response
    except (ValueError, OSError, KeyError, TypeError, IndexError, RuntimeError) as exc:
        fingerprint = "EVIDENCE_UNAVAILABLE" if request.get("operation") == "replay" else "INPUT_INVALID"
        return DeliveryError(fingerprint, str(exc)).response
