#!/usr/bin/env python3
"""执行包固定引用与文件三层保全；不产生权限或独立验收结论。"""
from __future__ import annotations
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import unicodedata

class RetentionError(ValueError):
    def __init__(self, code, detail=''):
        super().__init__(detail)
        self.code = code

def reject(code, detail=''):
    raise RetentionError(code, detail)

def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()

def sha(raw):
    return hashlib.sha256(raw).hexdigest()



def typed_sha256(raw, serialization, json_reader=json.loads):
    if serialization == "raw_bytes":
        return sha(raw)
    if serialization == "canonical_json":
        return sha(canonical(json_reader(raw)))
    reject("REFERENCE_DIGEST_INVALID", serialization)


def read(p):
    return json.loads(p.read_bytes())

def safe(root, raw, exists=False):
    if not isinstance(raw, str) or not raw or Path(raw).is_absolute() or '..' in Path(raw).parts:
        reject('REFERENCE_PATH_INVALID', str(raw))
    p = (root / raw).resolve()
    if not p.is_relative_to(root):
        reject('REFERENCE_PATH_ESCAPE', raw)
    if exists and not p.is_file():
        reject('ORIGINAL_UNAVAILABLE', raw)
    return p

def verify_seal(bundle):
    expected = read(bundle / 'seal.json')
    actual = {}
    for p in sorted(bundle.rglob('*')):
        if p.is_symlink():
            reject('BUNDLE_SYMLINK', str(p))
        if p.is_file() and p != bundle / 'seal.json':
            actual[p.relative_to(bundle).as_posix()] = sha(p.read_bytes())
    if expected != actual:
        reject('BUNDLE_TAMPERED', str(bundle))

def references(root, bundle, manifest=None, stack=(), verified=None):
    """验证整个供给图；返回实际固定实体，不读取 live 来源。"""
    bundle = bundle.resolve()
    if bundle in stack:
        reject('REFERENCE_CYCLE', str(bundle))
    if not bundle.is_relative_to(root):
        reject('REFERENCE_PATH_ESCAPE')
    verified = {} if verified is None else verified
    if bundle in verified:
        return verified[bundle]
    verify_seal(bundle)
    m = read(bundle / 'manifest.json') if manifest is None else manifest
    if m.get('schema_version') not in {'workflow_manifest_v1', 'workflow_manifest_v2'}:
        reject('BUNDLE_TAMPERED')
    spec, card = read(bundle / 'spec.json'), read(bundle / 'card.json')
    if m.get('task_id') != spec.get('task_id') or card.get('topology', {}).get('task_id') != m.get('task_id'):
        reject('REFERENCE_TASK_MISMATCH')
    if m['schema_version']=='workflow_manifest_v2' and (not card.get('role') or m.get('lane_role')!=card['role']):
        reject('REFERENCE_METADATA_INVALID','lane role')
    if m['schema_version']=='workflow_manifest_v1' and m.get('card_digest') != {'algorithm': 'sha256', 'serialization': 'canonical_json', 'value': sha(canonical(card))}:
        reject('BUNDLE_TAMPERED', 'card digest')
    result = []
    seen = set()
    for r in m['files']:
        safe(root, r['path'])
        identity=(r['path'],r['role'],r['digest']['serialization'])
        if identity in seen:
            reject('REFERENCE_DUPLICATE')
        seen.add(identity)
        if m['schema_version'] == 'workflow_manifest_v2':
            if (r.get('role') not in {'source','authority','governance','topology','background','contract','cases','independent_review'}
                    or r.get('source') != '@path' or r.get('use') != 'bind' or not r.get('raw_sha256')):
                reject('REFERENCE_METADATA_INVALID', r['path'])
        storage = r.get('storage_ref')
        if storage is None:
            p = safe(bundle, r['frozen_path'], True)
        else:
            if set(storage) != {'bundle', 'path'} or 'frozen_path' in r:
                reject('REFERENCE_STORAGE_INVALID')
            owner = safe(root, storage['bundle'])
            supplied = references(root, owner, stack=(*stack, bundle), verified=verified)
            p = safe(owner, storage['path'], True)
            if p not in {entity for _, entity in supplied}:
                reject('REFERENCE_STORAGE_INVALID', storage['path'])
        raw = p.read_bytes()
        d = r['digest']
        if d['algorithm'] != 'sha256' or d['serialization'] not in {'raw_bytes', 'canonical_json'}:
            reject('REFERENCE_DIGEST_INVALID')
        typed = typed_sha256(raw, d['serialization'])
        if typed != d['value'] or r.get('raw_sha256', sha(raw)) != sha(raw):
            reject('ORIGINAL_DRIFT', r['path'])
        result.append((r, p))
    verified[bundle] = result
    return result

def replay(root, bundle):
    pairs = references(root, bundle)
    rows = sorted([{'path': r['path'], 'role': r['role'], 'raw_sha256': sha(p.read_bytes())}
                   for r, p in pairs], key=lambda r: (r['path'], r['role']))
    return {'verdict': 'pass', 'bundle': bundle.relative_to(root).as_posix(),
            'reference_count': len(rows), 'raw_set_sha256': sha(canonical(rows))}

def git(root, *args, data=None, writing=False):
    """源 preflight 仅只读；writing=True 仅供独立 restore 空目标调用。"""
    env=dict(os.environ,GIT_OPTIONAL_LOCKS='0')
    result = subprocess.run(['git', '-C', str(root), '-c', 'core.quotepath=false', '-c', 'core.fsmonitor=false', *args],
                            input=data, capture_output=True, shell=False,env=env)
    if result.returncode:
        reject('RESTORE_GIT_FAILED' if writing else 'PREFLIGHT_GIT_FAILED',
               result.stderr.decode('utf-8', 'replace'))
    return result.stdout

def encode(raw):
    return base64.b64encode(raw).decode('ascii')

def decode(value):
    return base64.b64decode(value, validate=True)

def entity(raw, kind, mode):
    return {'exists': True, 'type': kind, 'mode': mode, 'raw_sha256': sha(raw),
            'raw_base64': encode(raw), 'bytes': len(raw)}

def absent():
    return {'exists': False, 'type': 'absent', 'mode': None, 'raw_sha256': None,
            'raw_base64': None, 'bytes': 0}

def logical(root, raw):
    """检查父目录，不跟随最后一段需保全的 symlink。"""
    if not isinstance(raw, str) or not raw or Path(raw).is_absolute() or '..' in Path(raw).parts:
        reject('PREFLIGHT_PATH_INVALID', str(raw))
    p = root / raw
    if '.git' in Path(raw).parts or not p.parent.resolve().is_relative_to(root):
        reject('PREFLIGHT_PATH_ESCAPE', raw)
    return p

def work_entity(root, raw):
    p = logical(root, raw)
    if not p.exists() and not p.is_symlink():
        return absent()
    s = p.lstat()
    if stat.S_ISLNK(s.st_mode):
        return entity(os.fsencode(os.readlink(p)), 'symlink', stat.S_IMODE(s.st_mode))
    if stat.S_ISREG(s.st_mode):
        return entity(p.read_bytes(), 'regular', stat.S_IMODE(s.st_mode))
    reject('PREFLIGHT_UNSUPPORTED_TYPE', raw)

def git_entity(root, mode, oid):
    if mode not in {'100644', '100755', '120000'}:
        reject('PREFLIGHT_UNSUPPORTED_GIT_MODE', mode)
    return dict(entity(git(root, 'cat-file', 'blob', oid), 'symlink' if mode == '120000' else 'regular', int(mode, 8)),
                git_mode=mode, oid=oid)

def diff_record(raw):
    # 完整 binary patch 为 authority；hunks 是另列的观察索引。
    starts = [m.start() for m in re.finditer(br'^@@ .*?@@.*$', raw, re.M)]
    hunks = []
    for i, start in enumerate(starts):
        end = starts[i+1] if i+1 < len(starts) else len(raw)
        next_file = raw.find(b'\ndiff --git ', start)
        if next_file >= 0:
            end = min(end, next_file+1)
        block = raw[start:end]
        hunks.append({'raw_sha256': sha(block), 'raw_base64': encode(block)})
    return {'raw_sha256': sha(raw), 'raw_base64': encode(raw), 'hunks': hunks}

DIFF_FLAGS = ('--binary', '--full-index', '--no-ext-diff', '--no-color', '--no-textconv', '--unified=0')

def capture(root, request):
    affected = request.get('affected_paths', [])
    if not isinstance(affected, list) or any(not isinstance(p, str) for p in affected):
        reject('PREFLIGHT_INVENTORY_INVALID')
    for p in affected:
        logical(root, p)
    try:
        probe = subprocess.run(['git', '-C', str(root), 'rev-parse', '--show-toplevel'], capture_output=True)
    except FileNotFoundError:
        probe = None
    is_git = probe is not None and probe.returncode == 0 and Path(os.fsdecode(probe.stdout.rstrip(b'\n'))).resolve() == root
    heads, indices, paths = {}, {}, set(affected)
    if is_git:
        head_probe = subprocess.run(['git', '-C', str(root), 'rev-parse', '--verify', 'HEAD'], capture_output=True)
        if head_probe.returncode == 0:
            for record in git(root, 'ls-tree', '-r', '-z', 'HEAD').split(b'\0'):
                if not record:
                    continue
                meta, raw_path = record.split(b'\t', 1)
                mode, kind, oid = meta.decode('ascii').split(' ')
                if kind != 'blob':
                    reject('PREFLIGHT_UNSUPPORTED_TYPE', kind)
                p = os.fsdecode(raw_path);logical(root, p)
                heads[p] = git_entity(root, mode, oid);paths.add(p)
        for record in git(root, 'ls-files', '--stage', '-z').split(b'\0'):
            if not record:
                continue
            meta, raw_path = record.split(b'\t', 1)
            mode, oid, stage = meta.decode('ascii').split(' ')
            p = os.fsdecode(raw_path);logical(root, p)
            indices.setdefault(p, []).append(dict(git_entity(root, mode, oid), stage=int(stage)));paths.add(p)
        untracked = [os.fsdecode(p) for p in git(root, 'ls-files', '--others', '--exclude-standard', '-z').split(b'\0') if p]
        paths.update(untracked)
        status = git(root, 'status', '--porcelain=v1', '-z', '--untracked-files=all')
        diffs = {'cached': diff_record(git(root, 'diff', '--cached', *DIFF_FLAGS)),
                 'unstaged': diff_record(git(root, 'diff', *DIFF_FLAGS))}
        ignored = [p for p in affected if subprocess.run(['git', '-C', str(root), 'check-ignore', '-q', '--', p], capture_output=True).returncode == 0]
        completeness = 'git_tracked_untracked_and_explicit_affected'
    else:
        explicit = request.get('explicit_inventory')
        if not isinstance(explicit, list) or not explicit or any(not isinstance(p, str) for p in explicit):
            reject('NO_GIT_INVENTORY_REQUIRED')
        paths.update(explicit);untracked=[];ignored=[];status=b'';diffs={}
        completeness = 'explicit_inventory_only'
    inventory = []
    normalized={}
    for raw in paths:
        key=unicodedata.normalize('NFC',raw)
        previous=normalized.get(key)
        if previous is not None and previous!=raw:
            first,second=logical(root,previous),logical(root,raw)
            if first.exists() and second.exists() and first.samefile(second):
                names=set(os.listdir(first.parent))
                if first.name not in names or second.name not in names:
                    reject('ENVIRONMENT_UNICODE_ALIAS',previous+' / '+raw)
        normalized[key]=raw
    for p in sorted(paths, key=os.fsencode):
        inventory.append({'path': p, 'path_base64': encode(os.fsencode(p)), 'head': heads.get(p, absent()),
                          'index': indices.get(p, []), 'worktree': work_entity(root, p),
                          'untracked': p in untracked, 'ignored_affected': p in ignored})
    snapshot = {'schema_version': 'workflow_file_state_v1', 'git': is_git, 'completeness': completeness,
                'affected_paths': affected, 'inventory': inventory, 'diffs': diffs,
                'status_base64': encode(status), 'diff_flags': list(DIFF_FLAGS)}
    snapshot['snapshot_sha256'] = sha(canonical(snapshot))
    return snapshot

def preflight(root, request):
    snapshot = capture(root, request)
    for key in ('inventory', 'diffs'):
        if 'declared_' + key in request and request['declared_' + key] != snapshot[key]:
            reject('PREFLIGHT_' + key.upper() + '_MISMATCH')
    if 'declared_snapshot' in request and request['declared_snapshot'] != snapshot:
        reject('PREFLIGHT_SNAPSHOT_MISMATCH')
    return {'verdict': 'pass', 'complete_diff': snapshot['git'], 'snapshot': snapshot}

def validate_snapshot(snapshot):
    original = dict(snapshot);claimed = original.pop('snapshot_sha256', None)
    if snapshot.get('schema_version') != 'workflow_file_state_v1' or claimed != sha(canonical(original)):
        reject('RESTORE_SNAPSHOT_INVALID')
    paths=set()
    for row in snapshot['inventory']:
        if row['path'] in paths or encode(os.fsencode(row['path'])) != row['path_base64']:
            reject('RESTORE_PATH_INVALID')
        paths.add(row['path'])
        for part in [row['head'], *row['index'], row['worktree']]:
            if part['exists']:
                raw=decode(part['raw_base64'])
                if part['type'] not in {'regular','symlink'} or sha(raw)!=part['raw_sha256'] or len(raw)!=part['bytes']:
                    reject('RESTORE_ENTITY_INVALID')
            elif part != absent():
                reject('RESTORE_ABSENT_INVALID')
    return snapshot

def restore(root, request):
    """显式空目录重建；不覆盖源仓，不复制原 .git/index。"""
    snapshot=validate_snapshot(request['snapshot'])
    raw_target=request.get('target')
    if not isinstance(raw_target,str) or not Path(raw_target).is_absolute():
        reject('RESTORE_TARGET_INVALID')
    target=Path(raw_target).resolve()
    if target==root or target.is_relative_to(root) or root.is_relative_to(target):
        reject('RESTORE_TARGET_ISOLATION_REQUIRED')
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        reject('RESTORE_TARGET_NOT_EMPTY')
    for row in snapshot['inventory']:
        logical(target,row['path'])
    target.mkdir(parents=True,exist_ok=True)
    if snapshot['git']:
        git(target,'init','-q',writing=True)
        git(target,'config','core.autocrlf','false',writing=True)
        git(target,'config','core.filemode','true',writing=True)
        def load_index(layer):
            git(target,'read-tree','--empty',writing=True)
            rows=[]
            for row in snapshot['inventory']:
                parts=[row['head']] if layer=='head' else row['index']
                for part in parts:
                    if not part['exists']:continue
                    oid=git(target,'hash-object','-w','--stdin',data=decode(part['raw_base64']),writing=True).strip()
                    prefix=part['git_mode'].encode()+b' '+oid
                    if layer=='index':prefix+=b' '+str(part['stage']).encode()
                    rows.append(prefix+b'\t'+os.fsencode(row['path'])+b'\0')
            if rows:git(target,'update-index','-z','--index-info',data=b''.join(rows),writing=True)
        if any(row['head']['exists'] for row in snapshot['inventory']):
            load_index('head');tree=git(target,'write-tree',writing=True).strip().decode()
            commit=git(target,'-c','user.name=SGE isolated restore','-c','user.email=restore@example.invalid',
                       'commit-tree',tree,data=b'isolated file-state restore\n',writing=True).strip().decode()
            git(target,'update-ref','HEAD',commit,writing=True)
        load_index('index')
    for row in snapshot['inventory']:
        part=row['worktree']
        if not part['exists']:continue
        p=logical(target,row['path']);p.parent.mkdir(parents=True,exist_ok=True)
        raw=decode(part['raw_base64'])
        if part['type']=='symlink':p.symlink_to(os.fsdecode(raw))
        else:p.write_bytes(raw);p.chmod(part['mode'])
    restored=capture(target,{'affected_paths':snapshot['affected_paths'],
                             'explicit_inventory':[row['path'] for row in snapshot['inventory']]})
    if restored!=snapshot:
        reject('RESTORE_READBACK_MISMATCH',str(target))
    return {'verdict':'pass','target':str(target),'snapshot_sha256':snapshot['snapshot_sha256'],
            'restored_paths':len(snapshot['inventory']),'cost_verdict':'not_measured_restore_operation'}
