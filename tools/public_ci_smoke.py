#!/usr/bin/env python3
"""Dependency-free hosted-CI smoke checks for the exact public package."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import sge_public
import stop_gate_smoke


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / ".codex/skills/sge-governed-checkpoints"
WORKFLOW = ROOT / ".github/workflows/candidate-checks.yml"
DELIVERY_CRITERION = "AC-CHECK"


def fail(code: str) -> None:
    raise SystemExit(code)


def run_json(*args: str, expected_codes: tuple[int, ...] = (0,)) -> dict[str, object]:
    completed = subprocess.run(
        [sys.executable, *args], cwd=ROOT, check=False, text=True, capture_output=True
    )
    if completed.returncode not in expected_codes:
        fail(f"public_ci_command_failed:{args[0]}:{completed.returncode}:{completed.stderr.strip()}")
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        fail(f"public_ci_non_json_output:{args[0]}:{exc}")


def check_public_kb(root: Path, distribution: dict[str, object]) -> int:
    """Check the complete distribution-defined KB scope, then its rendered bytes."""
    manifest_path = "kb/public_render_manifest_v1.json"
    renderer_path = "kb/tools/render_kb.py"
    allowed = {item["path"] for item in distribution["files"]}
    dependencies = set(distribution.get("runtime_dependencies", []))
    for path in (manifest_path, renderer_path):
        if path not in allowed or path not in dependencies:
            fail(f"public_kb_runtime_dependency_missing:{path}")
    try:
        manifest = json.loads((root / manifest_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        fail(f"public_kb_manifest_invalid:{manifest_path}:{exc}")
    if manifest.get("schema_version") != "kb_render_manifest_v1":
        fail("public_kb_manifest_invalid:schema_version")
    documents = manifest.get("documents")
    if not isinstance(documents, list) or not documents:
        fail("public_kb_manifest_invalid:documents")

    sources: set[str] = set()
    outputs: set[str] = set()
    for entry in documents:
        if not isinstance(entry, dict):
            fail("public_kb_manifest_invalid:document")
        source = "kb/" + sge_public._safe_relative(entry.get("source"))
        output = "kb/" + sge_public._safe_relative(entry.get("output"))
        if source in sources or output in outputs:
            fail(f"public_kb_duplicate_mapping:{source}:{output}")
        if source not in allowed:
            fail(f"public_kb_unexported_source:{source}")
        if output not in allowed:
            fail(f"public_kb_unexported_output:{output}")
        sources.add(source)
        outputs.add(output)
    expected = {path for path in allowed if path.startswith("kb/docs/") and path.endswith(".md")}
    if outputs != expected:
        fail(
            "public_kb_coverage_mismatch:"
            f"missing={','.join(sorted(expected - outputs))}:"
            f"extra={','.join(sorted(outputs - expected))}"
        )
    completed = subprocess.run(
        [sys.executable, renderer_path, "--manifest", manifest_path, "--check"],
        cwd=root, check=False, text=True, capture_output=True,
    )
    if completed.returncode:
        fail(f"public_kb_render_failed:{completed.returncode}:{completed.stderr.strip()}")
    print(completed.stdout, end="")
    return len(outputs)



def delivery_workspace(root: Path, *, evidence_name: str = "delivery-evidence.json"):
    """Make a minimal public example whose policy and reviewer have separate origins."""
    def put(name, value):
        source = root / name
        if isinstance(value, str):
            source.write_text(value, encoding="utf-8")
        else:
            source.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        return hashlib.sha256(source.read_bytes()).hexdigest()

    command = put("check.py", """from pathlib import Path
assert Path("data.txt").read_text(encoding="utf-8").startswith("ready")
print("verified")
""")
    put("data.txt", "ready")
    artifact = {"source": "example", "impact_known": True, "disposition": "preserve_original",
                "serialization": "raw_bytes"}
    contract = put("delivery.json", {
        "schema_version": "workflow_delivery_v1", "task_id": "public-smoke", "producer": "builder",
        "adoption": {"path": "policy.json", "mode": "delivery_v1"}, "acceptance_criteria_ids": [DELIVERY_CRITERION],
        "completion": {"require_independent_review": True, "required_case_ids": ["check"]},
        "evidence_index": evidence_name, "inventory_roots": ["."],
        "artifacts": [
            {**artifact, "artifact_id": role, "role": role, "path": name, "allowed_paths": [name]}
            for role, name in (("behavior", "data.txt"), ("authority", "policy.json"), ("oracle", "check.py"))
        ],
        "cases": [{
            "case_id": "check", "argv": ["{python}", "check.py"], "cwd": ".", "action": "check", "expected_exit": 0,
            "inputs": ["behavior"], "depends_on": [],
        }],
    })
    authority = put("policy.json", {
        "schema_version": "workflow_delivery_policy_v1", "task_id": "public-smoke",
        "mode": "delivery_v1", "producer": "builder", "reviewers": ["validation"],
        "review_paths": ["review.json"], "contract_sha256": contract,
        "command_sources": [{"path": "check.py", "sha256": command}],
    })
    return authority, contract


def delivery_review(root, contract_digest, candidate, *, acceptance_ids=(DELIVERY_CRITERION,)):
    data = root / "data.txt"
    review = root / "review.json"
    review.write_text(json.dumps({
        "schema_version": "workflow_delivery_review_v1", "task_id": "public-smoke", "producer": "builder",
        "reviewer": "validation", "candidate_id": candidate["candidate_id"], "round": 1,
        "layer": "independent_validation", "contract_sha256": contract_digest, "verdict": "pass",
        "run_ids": candidate["effective_run_ids"], "case_ids": list(acceptance_ids),
        "bindings": [{"path": "data.txt", "sha256": hashlib.sha256(data.read_bytes()).hexdigest(),
                      "serialization": "raw_bytes"}],
    }), encoding="utf-8")
    return hashlib.sha256(review.read_bytes()).hexdigest()


def delivery_smoke(root: Path, entry: Path = SKILL / "scripts/workflow_entry.py"):
    authority, contract = delivery_workspace(root)
    entry = str(entry)
    base = (entry, "delivery", "--repo", str(root), "--contract", "delivery.json", "--authority", "policy.json")

    def operation(name, *extra, pin=authority, codes=(0,)):
        return run_json(*base, "--expected-authority-sha256", pin, "--operation", name, *extra, expected_codes=codes)

    denied = operation("prepare", "--event-key", "first", pin="0" * 64, codes=(1,))
    if denied.get("fingerprint") != "AUTHORITY_SOURCE_DRIFT" or (root / "delivery-evidence.json").exists():
        fail("public_ci_delivery_adoption_fail_closed")
    prepared = operation("prepare", "--event-key", "first")
    if prepared.get("route") != "new_adopted" or len(prepared.get("run_ids", [])) != 1:
        fail("public_ci_delivery_execution_failed")
    index_path = root / "delivery-evidence.json"
    index = index_path.read_bytes()
    if operation("resume").get("route") != "unchanged" or index_path.read_bytes() != index:
        fail("public_ci_delivery_resume_failed")
    data = root / "data.txt"
    data.write_text("ready revision", encoding="utf-8")
    revised = operation("revise", "--event-key", "second")
    if revised.get("route") != "behavior" or revised.get("candidate_id") == prepared.get("candidate_id"):
        fail("public_ci_delivery_revision_failed")
    review_pin = delivery_review(root, contract, revised)
    review_args = ("--review", "review.json", "--expected-review-sha256", review_pin)
    closed = operation("close", "--event-key", "third", *review_args)
    closed_bytes = index_path.read_bytes()
    retried = operation("close", "--event-key", "third", *review_args)
    wrong_key = operation("close", "--event-key", "different", *review_args, codes=(1,))
    if retried != closed or wrong_key.get("fingerprint") != "EVENT_INPUT_CONFLICT" or index_path.read_bytes() != closed_bytes:
        fail("public_ci_delivery_close_key_binding_failed")
    projected = operation("project")
    if (closed.get("terminal") != "closed" or projected.get("closure_sha256") != closed.get("closure_sha256")
            or projected.get("projection", {}).get("terminal") != "closed"):
        fail("public_ci_delivery_projection_failed")
    historical = operation("replay", "--event-key", "first", "--expected-candidate-sha256", prepared["candidate_id"])
    if historical.get("candidate_id") != prepared["candidate_id"] or historical.get("historical") is not True:
        fail("public_ci_delivery_history_failed")

def main() -> None:
    stop_gate_smoke.run(SKILL)
    manifest = sge_public.load(ROOT)
    sge_public.validate(manifest, ROOT)
    public_kb_count = check_public_kb(ROOT, manifest)
    closure = sge_public.skill_runtime_closure(ROOT)
    required = [
        WORKFLOW,
        ROOT / "tools/sge_public.py",
        ROOT / "public_export_manifest_v1.json",
        SKILL / "SKILL.md",
        SKILL / "scripts/task_classifier.py",
        SKILL / "scripts/topology_gate.py",
        SKILL / "scripts/managed_activation.py",
        SKILL / "scripts/workflow_delivery.py",
        SKILL / "schemas/task_classification_v2.schema.json",
        SKILL / "schemas/topology_gate_v1.schema.json",
        SKILL / "schemas/managed_activation_v1.schema.json",
        SKILL / "fixtures/authority-v2/digest-manifest.json",
    ]
    missing = [path.relative_to(ROOT).as_posix() for path in required if not path.is_file()]
    if missing:
        fail("public_ci_layout_missing:" + ",".join(missing))

    workflow = WORKFLOW.read_text(encoding="utf-8")
    forbidden = ("tests/", "Dashboard/", "/" + "Users/", "${{ secrets.")
    hit = next((token for token in forbidden if token in workflow), None)
    if hit:
        fail(f"public_ci_private_dependency:{hit}")
    for command in ("python3 tools/sge_public.py doctor", "python3 tools/public_ci_smoke.py"):
        if command not in workflow:
            fail(f"public_ci_command_missing:{command}")

    python_files = sorted(
        path for path in ROOT.rglob("*.py") if ".git" not in path.parts and "Dashboard" not in path.parts
    )
    if not python_files:
        fail("public_ci_python_inventory_empty")
    for path in python_files:
        compile(path.read_text(encoding="utf-8"), path.as_posix(), "exec")

    with tempfile.TemporaryDirectory(prefix="sge-public-ci-") as tmp:
        tmp_root = Path(tmp)
        facts = {
            "tracked_work": True,
            "multi_repository_change": False,
            "runtime_or_schema_change": True,
            "acceptance_gate_change": False,
            "persistent_state_change": False,
            "external_release": False,
            "independent_validation_required": True,
            "delegated_topology_required": True,
            "read_only": False,
        }
        classifier_input = tmp_root / "facts.json"
        classifier_input.write_text(
            json.dumps({"input_version": "v2", "task_facts": facts}), encoding="utf-8"
        )
        classification = run_json(
            str(SKILL / "scripts/task_classifier.py"), str(classifier_input)
        )
        if classification.get("classification") != "governed_implementation":
            fail("public_ci_classifier_smoke_failed")

        classification_path = tmp_root / "classification.json"
        classification_path.write_text(json.dumps(classification), encoding="utf-8")
        plan = run_json(
            str(SKILL / "scripts/topology_gate.py"), "plan", str(classification_path)
        )
        if not plan.get("required_lanes"):
            fail("public_ci_topology_smoke_failed")

        activation_input = tmp_root / "activation.json"
        activation_input.write_text("{}", encoding="utf-8")
        activation = run_json(
            str(SKILL / "scripts/managed_activation.py"),
            "activation",
            str(activation_input),
            expected_codes=(1,),
        )
        if activation.get("activation_verdict") != "blocked":
            fail("public_ci_activation_fail_closed_smoke_failed")

        delivery_root = tmp_root / "delivery"
        delivery_root.mkdir()
        delivery_smoke(delivery_root)

    print(
        f"public_ci_smoke:pass:compiled={len(python_files)}:runtime_closure={len(closure)}"
        f":public_kb={public_kb_count}"
    )


if __name__ == "__main__":
    main()
