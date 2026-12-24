"""只读核对宿主已固定的审查材料。可读性不授予权限，也不证明已审查。"""
from __future__ import annotations

import hashlib
import json
import re
import stat
from pathlib import Path
from typing import NoReturn


NAME = "review-heuristics"
ENTRY = NAME + "/SKILL.md"
ALGORITHM = "sha256-sorted-json-rows-v1"
BINDING_FIELDS = {"schema_version", "session_id", "task_id", "role", "review_target", "requirement", "selection"}
SELECTION_FIELDS = {"source", "root", "version", "contract_version", "entry", "tree_algorithm", "tree_sha256"}


def reject(code: str, reason: str) -> NoReturn:
    raise ValueError(f"REVIEW_HEURISTICS_{code}: {reason}。请核对原任务授权，恢复原绑定和受信版本后复验。")


def require_regular(path: Path) -> None:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o111:
        reject("UNSAFE_FILE", "只接受无链接且不可执行的普通文件")


def package_files(root: Path, expected: str) -> dict[str, bytes]:
    """按 v1 比较所有目录与文件。入口和身份直接取计算摘要时的同一份字节。"""
    rows = []
    required = {}
    pending = [root]
    while pending:
        for item in pending.pop().iterdir():
            relative = item.relative_to(root).as_posix()
            if stat.S_ISDIR(item.lstat().st_mode):
                rows.append([relative, "d"])
                pending.append(item)
                continue
            require_regular(item)
            raw = item.read_bytes()
            rows.append([relative, "f", hashlib.sha256(raw).hexdigest()])
            if relative in {"SKILL.md", "identity.json"}:
                required[relative] = raw
    encoded = json.dumps(sorted(rows), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if hashlib.sha256(encoded).hexdigest() != expected:
        reject("TREE_DRIFT", "目录内容与初始选择不符，禁止直接采用新摘要")
    if len(required) != 2:
        reject("IDENTITY", "缺少准确命名的入口或身份文件")
    return required


def verify_package(selection: dict, parse_json) -> str:
    if (not isinstance(selection, dict) or set(selection) != SELECTION_FIELDS
            or not all(isinstance(v, str) and v.strip() and v.strip() == v for v in selection.values())):
        reject("SELECTION", "选择记录缺失、歧义或字段不合法")
    if selection["source"] not in {"local_candidate", "test_double"}:
        reject("SOURCE", "来源未获本地入口支持，不允许隐式查找其他副本")
    if (selection["contract_version"] != "v1" or selection["entry"] != ENTRY
            or selection["tree_algorithm"] != ALGORITHM
            or not re.fullmatch("[0-9a-f]{64}", selection["tree_sha256"])):
        reject("CONTRACT", "调用约定、入口或目录摘要格式不兼容")
    root = Path(selection["root"])
    if (not root.is_absolute() or str(root) != selection["root"] or root.name != NAME
            or ".." in root.parts or root.resolve(strict=True) != root or not root.is_dir()):
        reject("ROOT", "所选位置必须为无链接的规范绝对目录")
    files = package_files(root, selection["tree_sha256"])
    identity = parse_json(files["identity.json"].decode("utf-8"))
    expected = {"name": NAME, "version": selection["version"], "contract_version": "v1", "entry": ENTRY}
    if not isinstance(identity, dict) or any(identity.get(k) != v for k, v in expected.items()):
        reject("IDENTITY", "包身份与已选名称、版本或入口不符")
    if "tree_digest" in identity:
        tree = identity["tree_digest"]
        if (not isinstance(tree, dict) or tree.get("algorithm") != ALGORITHM
                or tree.get("root", NAME + "/") != NAME + "/"):
            reject("CONTRACT", "身份文件声明的目录摘要算法或根目录不兼容")
    # 只识别入口头部的唯一调用名，不执行文档，也不依赖内部索引和方法名。
    lines = files["SKILL.md"].decode("utf-8").splitlines()
    if not lines or lines[0] != "---" or "---" not in lines[1:]:
        reject("ENTRY", "入口缺少技能头部")
    header = lines[1:lines.index("---", 1)]
    names = [line for line in header if re.match(r"^\s*[\"']?name[\"']?\s*:", line)]
    if len(names) != 1 or not re.fullmatch(r"""name\s*:\s*(["']?)review-heuristics\1\s*""", names[0]):
        reject("ENTRY", "入口调用名缺失、歧义或与包身份不同")
    return str(root / "SKILL.md")


def check_binding(card: dict, refs: list, repo: Path, parse_json) -> dict:
    """仅消费宿主所选的一个绑定。初选无包和选后失效分别处理。"""
    if len(refs) != 1:
        reject("CONFLICT", "一个审查任务只能引用一份选择记录")
    ref = refs[0]
    path = repo / ref["path"]
    if (".." in path.parts or path.resolve(strict=True) != path
            or path.relative_to(repo).as_posix() != ref["path"]):
        reject("BINDING", "选择记录必须使用仓内无链接的规范相对路径")
    require_regular(path)
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != ref["sha256"]:
        reject("BINDING", "选择记录在复验期间发生变化")
    binding = parse_json(raw.decode("utf-8"))
    if (not isinstance(binding, dict) or set(binding) != BINDING_FIELDS
            or binding["schema_version"] != "review_heuristics_binding_v1"
            or type(binding["review_target"]) is not bool
            or binding["requirement"] not in ("disabled", "optional", "required")):
        reject("BINDING", "选择记录格式、审查对象或要求不合法")
    if (card["role"] not in {"design", "semantic", "validation"} or binding["role"] != card["role"]
            or binding["session_id"] != card["session_id"] or binding["task_id"] != card["topology"]["task_id"]):
        reject("TASK", "角色、任务或会话不符")
    requirement = binding["requirement"]
    selection = binding["selection"]
    if requirement == "disabled" or not binding["review_target"]:
        if selection is not None or requirement == "required":
            reject("CONFLICT", "停用或无审查目标与已选包或必需约定冲突")
        state = "disabled" if requirement == "disabled" else "not_applicable"
        return {"state": state, "selection": None}
    if selection is None:
        if requirement == "required":
            reject("REQUIRED", "指定包缺失，请先取得受信交接并由宿主重新下发")
        return {"state": "optional_unavailable", "selection": None}
    # 当前外层宿主没有此选装项。独立入口不代替宿主解析锁或授权覆盖。
    lock = repo / ".sge" / "skills.lock.json"
    if lock.parent.is_symlink() or lock.is_symlink() or lock.exists():
        reject("LOCK", "项目锁不支持此独立选择，须由宿主核准接入")
    entry_path = verify_package(selection, parse_json)
    return {"state": "ready", "selection": selection, "entry_path": entry_path}
