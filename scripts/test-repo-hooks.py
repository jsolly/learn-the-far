#!/usr/bin/env python3
"""Exercise this repository's hook trust with real Git and an isolated home."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parent.parent


def tool_chain(name):
    """Every executable `name` on PATH, in PATH order, one per distinct file.

    A wrapper first on PATH, such as a hosted session's rm guard, runs the next
    match, so a fixture PATH keeps the whole chain to stay runnable."""
    chain, seen = [], set()
    for entry in os.environ.get('PATH', '').split(os.pathsep):
        candidate = Path(entry) / name
        if entry and candidate.is_file() and os.access(candidate, os.X_OK) and candidate.resolve() not in seen:
            seen.add(candidate.resolve())
            chain.append(candidate)
    if not chain:
        raise AssertionError(f'{name} is not on PATH')
    return chain


BUNDLE = ('config/agents/repository.json', 'gate/gate-lib.sh', 'gate/hooks/pre-commit',
          'scripts/repo-hooks.py', 'scripts/repo-python.sh', 'scripts/setup-agent-environment.sh')


class HookTrust(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name).resolve()
        self.root = self.scratch / 'repo'
        self.home = self.scratch / 'home'
        self.root.mkdir()
        self.home.mkdir()
        config = self.home / 'fixture.gitconfig'
        config.write_text('[maintenance]\n    auto = false\n')
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(('GIT_', 'PYTHON'))}
        self.env.update(HOME=str(self.home), GIT_CONFIG_GLOBAL=str(config), GIT_CONFIG_NOSYSTEM='1',
                        GIT_AUTHOR_NAME='fixture', GIT_AUTHOR_EMAIL='fixture@example.invalid',
                        GIT_COMMITTER_NAME='fixture', GIT_COMMITTER_EMAIL='fixture@example.invalid')
        self.git('init', '-q', '-b', 'main')
        for name in BUNDLE:
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(SOURCE / name, target)
        slug = json.loads((self.root / 'config/agents/repository.json').read_text())['repo']
        self.git('remote', 'add', 'origin', 'https://github.com/' + slug + '.git')
        (self.root / '.git-hooks').mkdir()
        floor = (SOURCE / '.git-hooks/pre-commit').read_text().splitlines()[1]
        hook = self.root / '.git-hooks/pre-commit'
        hook.write_text('#!/usr/bin/env bash\n' + floor + '''
set -euo pipefail
owner="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
source "$owner/gate/gate-lib.sh"
gate_enter_committing_tree "${BASH_SOURCE[0]}"
printf 'fixture-root=%s\\n' "$ROOT"
printf 'hook-mode=%s\\n' "${GATE_HOOK:-commit}"
gate_gitleaks_bin() { printf '%s\\n' "$ROOT/tools/fixture-gitleaks"; }
gate_secrets_scan_staged
''')
        hook.chmod(0o755)
        tools = self.root / 'tools'
        tools.mkdir()
        scanner = tools / 'fixture-gitleaks'
        scanner.write_text('''#!/usr/bin/env bash
if git diff --cached --text | grep -q REPO_FIXTURE_SECRET; then
  echo fixture-secret-found >&2
  exit 1
fi
''')
        scanner.chmod(0o755)
        (self.root / 'content.txt').write_text('safe baseline\n')
        self.git('add', '-A')
        self.git('commit', '-qm', 'fixture baseline')
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        self.tool('install', check=True)
        self.hooks = Path(self.git('config', '--get', 'core.hooksPath').stdout.strip())
        self.installed = self.hooks.parent / 'scripts/repo-hooks.py'

    def git(self, *args, root=None, check=True):
        return subprocess.run(['git', '-C', str(root or self.root), *args], env=self.env,
                              text=True, capture_output=True, check=check)

    def tool(self, command, *args, installed=False, check=False):
        path = self.installed if installed else self.root / 'scripts/repo-hooks.py'
        return subprocess.run([sys.executable, '-I', str(path), command, '--root', str(self.root), *args],
                              cwd=self.root, env=self.env, text=True, capture_output=True, check=check)

    def dispatch(self, root=None):
        return subprocess.run([str(self.hooks / 'pre-commit')], cwd=root or self.root,
                              env=self.env, text=True, capture_output=True)

    def test_fresh_home_and_linked_worktree_run_the_committing_tree(self):
        self.assertFalse((self.home / 'code/dotagents').exists())
        result = self.dispatch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('fixture-root=' + str(self.root), result.stdout)
        linked = self.scratch / 'linked'
        self.git('worktree', 'add', '-qb', 'linked', str(linked))
        result = self.dispatch(linked)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('fixture-root=' + str(linked), result.stdout)

    def test_unreviewed_library_is_not_executed_or_installed(self):
        lib = self.root / 'gate/gate-lib.sh'
        marker = self.scratch / 'untrusted-executed'
        lib.write_text('touch "' + str(marker) + '"\n' + lib.read_text())
        before = self.git('config', '--get', 'core.hooksPath').stdout
        self.assertNotEqual(self.dispatch().returncode, 0)
        self.assertNotEqual(self.tool('install', installed=True).returncode, 0)
        self.assertFalse(marker.exists())
        self.assertEqual(before, self.git('config', '--get', 'core.hooksPath').stdout)

    def test_exact_bundle_approval_can_be_revoked(self):
        hook = self.root / '.git-hooks/pre-commit'
        hook.write_text(hook.read_text() + '\necho reviewed-change\n')
        digest = self.tool('digest', installed=True, check=True).stdout.strip()
        self.tool('approve', '--digest', digest, installed=True, check=True)
        self.assertEqual(self.dispatch().returncode, 0)
        self.git('config', '--local', '--unset-all', 'repo.trustedGateBundle')
        self.assertNotEqual(self.dispatch().returncode, 0)

    def test_origin_and_symlink_changes_refuse_valid_bundle(self):
        self.assertEqual(self.dispatch().returncode, 0)
        self.git('remote', 'set-url', 'origin', 'https://github.com/foreign/fixture.git')
        self.assertNotEqual(self.dispatch().returncode, 0)
        slug = json.loads((self.root / 'config/agents/repository.json').read_text())['repo']
        self.git('remote', 'set-url', 'origin', 'https://github.com/' + slug + '.git')
        self.assertEqual(self.dispatch().returncode, 0)
        hook = self.root / '.git-hooks/pre-commit'
        outside = self.scratch / 'outside-hook'
        outside.write_bytes(hook.read_bytes())
        outside.chmod(0o755)
        hook.unlink()
        hook.symlink_to(outside)
        self.assertNotEqual(self.dispatch().returncode, 0)

    def test_actual_commits_scan_both_temporary_index_forms(self):
        for options in [('-a',), ('--', 'content.txt')]:
            with self.subTest(options=options):
                (self.root / 'content.txt').write_text('REPO_FIXTURE_SECRET\n')
                result = self.git('commit', '-m', 'must refuse', *options, check=False)
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn('fixture-secret-found', result.stderr)
                (self.root / 'content.txt').write_text('safe updated ' + str(options) + '\n')
                result = self.git('commit', '-m', 'safe commit', *options, check=False)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_pre_push_dispatcher_sets_push_mode_and_commit_dispatch_clears_it(self):
        pushed = subprocess.run(
            [str(self.hooks / 'pre-push'), 'origin', 'https://example.invalid/fixture.git'],
            cwd=self.root, env=self.env, text=True, capture_output=True, input='')
        self.assertEqual(pushed.returncode, 0, pushed.stderr)
        self.assertIn('hook-mode=pre-push', pushed.stdout)
        self.assertIn('fixture-root=' + str(self.root), pushed.stdout)
        self.assertEqual(stat.S_IMODE((self.hooks / 'pre-push').stat().st_mode), 0o755)
        env = dict(self.env)
        env['GATE_HOOK'] = 'pre-push'
        committed = subprocess.run([str(self.hooks / 'pre-commit')], cwd=self.root, env=env,
                                   text=True, capture_output=True)
        self.assertEqual(committed.returncode, 0, committed.stderr)
        self.assertIn('hook-mode=commit', committed.stdout)

    def test_tampered_pre_push_dispatcher_is_refused(self):
        path = self.hooks / 'pre-push'
        original = path.read_bytes()
        path.write_bytes(original + b'\n# tamper\n')
        result = self.tool('verify', installed=True)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('dispatcher', result.stderr)
        path.write_bytes(original)
        self.tool('verify', installed=True, check=True)


    def legacy_upgrade_fixture(self):
        """Install the frozen real pre-migration helper, then prepare a new candidate."""
        candidate = (self.root / 'scripts/repo-hooks.py').read_bytes()
        marker = self.root / 'config/agents/repository.json'
        legacy = self.root / '.repo-independent.json'
        marker.rename(legacy)
        (self.root / 'scripts/repo-hooks.py').write_bytes((SOURCE / 'scripts/fixtures/repo-hooks-legacy.py').read_bytes())
        self.git('add', '-A')
        self.git('-c', 'core.hooksPath=/dev/null', 'commit', '-qm', 'reviewed old format')
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        self.tool('install', check=True)
        self.hooks = Path(self.git('config', '--get', 'core.hooksPath').stdout.strip())
        self.installed = self.hooks.parent / 'scripts/repo-hooks.py'
        legacy.rename(marker)
        (self.root / 'scripts/repo-hooks.py').write_bytes(candidate)
        return self.tool('digest', check=True).stdout.strip()

    def test_actual_legacy_installation_upgrades_by_exact_reviewed_approval(self):
        digest = self.legacy_upgrade_fixture()
        self.assertNotEqual(self.tool('approve', '--digest', digest).returncode, 0)
        self.assertNotEqual(self.tool('install').returncode, 0)
        self.assertNotEqual(self.tool('approve-upgrade', '--digest', '0' * 64).returncode, 0)
        self.tool('approve-upgrade', '--digest', digest, check=True)
        self.tool('approve-upgrade', '--digest', digest, check=True)
        values = self.git('config', '--get-all', 'repo.trustedGateBundle').stdout.splitlines()
        self.assertEqual(values.count(digest), 1)
        self.tool('install', check=True)
        self.tool('verify', check=True)
        self.tool('approve-upgrade', '--digest', digest, check=True)
        self.hooks = Path(self.git('config', '--get', 'core.hooksPath').stdout.strip())
        self.assertEqual(self.dispatch().returncode, 0)

    def test_upgrade_reauthorizes_old_snapshot_and_preserves_failed_approval(self):
        digest = self.legacy_upgrade_fixture()
        self.git('update-ref', '-d', 'refs/remotes/origin/main')
        result = self.tool('approve-upgrade', '--digest', digest)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Legacy installed bundle is not', result.stderr)
        self.assertNotEqual(self.git('config', '--get-all', 'repo.trustedGateBundle', check=False).returncode, 0)
        old_digest = self.hooks.parent.name
        self.git('config', '--local', '--add', 'repo.trustedGateBundle', old_digest)
        self.tool('approve-upgrade', '--digest', digest, check=True)
        self.tool('install', check=True)

    def test_upgrade_refuses_snapshot_metadata_dispatcher_and_bundle_tamper(self):
        digest = self.legacy_upgrade_fixture()
        version = self.hooks.parent
        for rel in ('installation.json', 'hooks/pre-commit', 'gate/gate-lib.sh'):
            with self.subTest(path=rel):
                path = version / rel
                original = path.read_bytes()
                path.write_bytes(original + b'\n# tamper\n')
                self.assertNotEqual(self.tool('approve-upgrade', '--digest', digest).returncode, 0)
                path.write_bytes(original)
        self.git('remote', 'set-url', 'origin', 'https://github.com/other/fixture.git')
        self.assertNotEqual(self.tool('approve-upgrade', '--digest', digest).returncode, 0)

    def test_legacy_upgrade_refuses_unsafe_modes_without_changing_trust(self):
        digest = self.legacy_upgrade_fixture()
        version = self.hooks.parent
        self.git('config', '--local', '--add', 'repo.trustedGateBundle', version.name)
        config = self.root / '.git/config'
        before_config = config.read_bytes()
        before_approvals = self.git('config', '--get-all', 'repo.trustedGateBundle').stdout
        before_hooks = self.git('config', '--get', 'core.hooksPath').stdout
        cases = (('.repo-independent.json', 0o755),
                 ('installation.json', 0o666),
                 ('hooks/pre-commit', 0o744))
        for rel, unsafe_mode in cases:
            with self.subTest(path=rel, mode=oct(unsafe_mode)):
                path = version / rel
                original_mode = stat.S_IMODE(path.stat().st_mode)
                original_bytes = path.read_bytes()
                try:
                    path.chmod(unsafe_mode)
                    result = self.tool('approve-upgrade', '--digest', digest)
                    self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertEqual(config.read_bytes(), before_config)
                    self.assertEqual(self.git('config', '--get-all', 'repo.trustedGateBundle').stdout,
                                     before_approvals)
                    self.assertEqual(self.git('config', '--get', 'core.hooksPath').stdout, before_hooks)
                    self.assertEqual(path.read_bytes(), original_bytes)
                finally:
                    path.chmod(original_mode)
        # Each independent mode mutation is restored; the valid snapshot still upgrades.
        self.tool('approve-upgrade', '--digest', digest, check=True)
        self.tool('install', check=True)
        self.tool('verify', check=True)

    def test_existing_destination_with_extra_hook_is_refused_before_reconfiguration(self):
        digest = self.legacy_upgrade_fixture()
        self.tool('approve-upgrade', '--digest', digest, check=True)
        before = self.git('config', '--get', 'core.hooksPath').stdout
        spec = importlib.util.spec_from_file_location('candidate_hooks', self.root / 'scripts/repo-hooks.py')
        candidate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(candidate)
        _, common, slug = candidate.context(self.root)
        actual_digest, payload = candidate.bundle(self.root, slug)
        self.assertEqual(actual_digest, digest)
        destination = candidate.snapshot(common / 'repo-hooks/versions', digest, payload, slug)
        extra = destination / 'hooks/post-checkout'
        extra.write_text('#!/bin/sh\ntouch "' + str(self.root / 'unreviewed-hook-ran') + '"\n')
        extra.chmod(0o755)
        result = self.tool('install')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Unexpected hook', result.stderr)
        self.assertEqual(self.git('config', '--get', 'core.hooksPath').stdout, before)
        self.git('checkout', '-q', '--detach', 'HEAD')
        self.assertFalse((self.root / 'unreviewed-hook-ran').exists())

    def test_current_layout_refuses_old_missing_and_symlinked_manifest_owners(self):
        marker = self.root / 'config/agents/repository.json'
        original = marker.read_bytes()
        marker.unlink()
        result = self.tool('digest')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Missing config/agents/repository.json', result.stderr)
        marker.write_bytes(original)
        retired = self.root / '.repo-independent.json'
        retired.symlink_to('missing')
        self.assertNotEqual(self.tool('digest').returncode, 0)
        retired.unlink()
        marker.unlink(); marker.symlink_to(self.root / 'outside-manifest')
        self.assertNotEqual(self.tool('digest').returncode, 0)

    def test_protected_new_source_installs_over_old_snapshot_without_approval(self):
        self.legacy_upgrade_fixture()
        self.git('add', '-A')
        self.git('-c', 'core.hooksPath=/dev/null', 'commit', '-qm', 'reviewed new format')
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        self.tool('install', check=True)
        self.tool('verify', check=True)
        self.assertNotEqual(self.git('config', '--get-all', 'repo.trustedGateBundle', check=False).returncode, 0)

    def test_install_metadata_is_private_under_each_supported_umask(self):
        hook = self.root / '.git-hooks/pre-commit'
        for mask in (0o000, 0o022, 0o077):
            with self.subTest(umask=oct(mask)):
                hook.write_text(hook.read_text() + '\n# fresh snapshot for umask ' + oct(mask) + '\n')
                digest = self.tool('digest', check=True).stdout.strip()
                self.git('config', '--local', '--add', 'repo.trustedGateBundle', digest)
                for _ in range(2):
                    result = subprocess.run([sys.executable, '-I', str(self.root / 'scripts/repo-hooks.py'),
                                             'install', '--root', str(self.root)], cwd=self.root,
                                            env=self.env, capture_output=True, text=True, umask=mask)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.tool('verify', check=True)
                configured = subprocess.check_output(['git', '-C', str(self.root), 'config', '--local',
                                                      '--get', 'core.hooksPath'], env=self.env, text=True).strip()
                metadata = Path(configured).parent / 'installation.json'
                self.assertEqual(stat.S_IMODE(metadata.stat().st_mode), 0o600)

    def test_install_rejects_invalid_fresh_snapshot_before_registration(self):
        spec = importlib.util.spec_from_file_location('fixture_current_hooks', self.root / 'scripts/repo-hooks.py')
        current = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(current)
        root, common, slug = current.context(self.root)
        original_snapshot = current.snapshot
        hook = self.root / '.git-hooks/pre-commit'
        for failure in ('unsafe-mode', 'malformed-json'):
            with self.subTest(failure=failure):
                hook.write_text(hook.read_text() + '\n# new snapshot failure ' + failure + '\n')
                digest, payload = current.bundle(root, slug)
                self.git('config', '--local', '--add', 'repo.trustedGateBundle', digest)
                config = common / 'config'
                before = config.read_bytes()

                def corrupt_publication(parent, selected_digest, selected_payload, selected_slug):
                    version = original_snapshot(parent, selected_digest, selected_payload, selected_slug)
                    metadata = version / 'installation.json'
                    if failure == 'unsafe-mode':
                        metadata.chmod(0o666)
                    else:
                        metadata.write_text('{invalid-json')
                    return version

                with patch.object(current, 'snapshot', side_effect=corrupt_publication):
                    with self.assertRaises(ValueError):
                        current.install(root, common, slug, digest, payload)
                self.assertEqual(config.read_bytes(), before)




class PublicMiseBootstrap(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        (self.root / 'scripts').mkdir()
        shutil.copy2(SOURCE / 'scripts/repo-python.sh', self.root / 'scripts/repo-python.sh')
        self.path = [self.bin]
        for name in ('bash', 'chmod', 'cp', 'dirname', 'install', 'mktemp', 'rm'):
            for depth, target in enumerate(tool_chain(name)):
                if depth == len(self.path):
                    self.path.append(self.root / f'bin-next-{depth}')
                    self.path[depth].mkdir()
                (self.path[depth] / name).symlink_to(target)
        (self.bin / 'python3').symlink_to(sys.executable)
        self.executions = self.root / 'executed'
        self.downloads = self.root / 'downloads'
        self.payload = self.root / 'downloaded-payload'
        self.payload.write_text('#!/usr/bin/env bash\nprintf "verified-run\\n" >> "$BOOTSTRAP_EXECUTIONS"\nprintf "mise fixture\\n"\n')
        self.script(self.bin / 'uname', '#!/usr/bin/env bash\nif [[ "$1" == -s ]]; then echo "${FIXTURE_SYSTEM:-Linux}"; else echo "${FIXTURE_ARCH:-x86_64}"; fi\n')
        self.script(self.bin / 'curl', '''#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$BOOTSTRAP_DOWNLOADS"
[[ "${FIXTURE_DOWNLOAD_FAIL:-0}" == 0 ]] || exit "$FIXTURE_DOWNLOAD_FAIL"
while [[ "$1" != -o ]]; do shift; done
cp "$BOOTSTRAP_PAYLOAD" "$2"
''')
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(('GIT_', 'PYTHON'))}
        self.env.update(HOME=str(self.root), PATH=os.pathsep.join(map(str, self.path)),
                        BOOTSTRAP_EXECUTIONS=str(self.executions), BOOTSTRAP_DOWNLOADS=str(self.downloads),
                        BOOTSTRAP_PAYLOAD=str(self.payload))

    @staticmethod
    def script(path, text):
        path.write_text(text)
        path.chmod(0o755)

    def provision(self, *, checksum=None, extra=None):
        import hashlib
        text = (SOURCE / 'scripts/setup-agent-environment.sh').read_text()
        start = text.index('install_public_mise() (')
        body = text[start:text.index('\n)\n', start) + 3]
        self.assertEqual(body.count("destination='/usr/local/bin/mise'"), 1)
        body = body.replace("destination='/usr/local/bin/mise'", "destination='" + str(self.bin / 'mise') + "'")
        digest = checksum or hashlib.sha256(self.payload.read_bytes()).hexdigest()
        for pinned in ('e79ae57945034903aee8aa2ea66b4c7ca9cd4f4edd5a8a78a589cbae6d0f428a',
                       'f344c6961190ed2f68e595ed7cb4f03c36c17812bd608886bec799a3082180ff'):
            self.assertEqual(body.count(pinned), 1)
            body = body.replace(pinned, digest)
        command = 'set -euo pipefail\nroot="$1"\n' + body + '\ninstall_public_mise\n'
        return subprocess.run([str(self.bin / 'bash'), '-c', command, 'fixture', str(self.root)],
                              cwd=self.root, env={**self.env, **(extra or {})},
                              text=True, capture_output=True)

    def test_verified_download_installs_once_without_global_config(self):
        result = self.provision()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.bin / 'mise').read_bytes(), self.payload.read_bytes())
        self.assertEqual(stat.S_IMODE((self.bin / 'mise').stat().st_mode), 0o755)
        self.assertTrue(self.executions.exists())
        result = self.provision()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.downloads.read_text().splitlines()), 1)
        self.assertFalse((self.root / '.config/mise/config.toml').exists())

    def test_bad_checksum_never_executes_or_installs_download(self):
        result = self.provision(checksum='0' * 64)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('checksum', result.stderr)
        self.assertFalse(self.executions.exists())
        self.assertFalse((self.bin / 'mise').exists())

    def test_failed_download_does_not_install(self):
        result = self.provision(extra={'FIXTURE_DOWNLOAD_FAIL': '1'})
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.executions.exists())
        self.assertFalse((self.bin / 'mise').exists())

    def test_download_timeout_is_bounded_and_never_installs(self):
        result = self.provision(extra={'FIXTURE_DOWNLOAD_FAIL': '28'})
        self.assertEqual(result.returncode, 28, result.stderr)
        args = self.downloads.read_text().split()
        for flag in ('--connect-timeout', '--max-time', '--retry-max-time'):
            self.assertIn(flag, args)
            self.assertGreater(float(args[args.index(flag) + 1]), 0)
        self.assertFalse(self.executions.exists())
        self.assertFalse((self.bin / 'mise').exists())

    def test_unrunnable_verified_binary_is_not_installed(self):
        self.payload.write_text('#!/usr/bin/env bash\nexit 19\n')
        result = self.provision()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.bin / 'mise').exists())

    def test_arm64_uses_its_pinned_release_asset(self):
        result = self.provision(extra={'FIXTURE_ARCH': 'aarch64'})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('mise-v2026.9.12-linux-arm64', self.downloads.read_text())

    def test_unsupported_host_refuses_without_downloading(self):
        result = self.provision(extra={'FIXTURE_SYSTEM': 'Darwin'})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Install mise', result.stderr)
        self.assertFalse(self.downloads.exists())
        self.assertFalse((self.bin / 'mise').exists())

    def test_existing_nonexecutable_destination_is_preserved(self):
        destination = self.bin / 'mise'
        destination.write_text('existing useful content\n')
        destination.chmod(0o600)
        result = self.provision()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(destination.read_text(), 'existing useful content\n')
        self.assertFalse(self.downloads.exists())


class SecurityPins(unittest.TestCase):
    def test_gitleaks_pins_live_in_mise_lock_and_the_commit_gate_only(self):
        lib = (SOURCE / 'gate/gate-lib.sh').read_text()
        lock = (SOURCE / 'mise.lock').read_text()
        ci = (SOURCE / '.github/workflows/ci.yml').read_text()
        version = lib.split('GATE_GITLEAKS_VERSION=', 1)[1].split('\n', 1)[0]
        self.assertIn(f'[[tools.gitleaks]]\nversion = "{version}"\n', lock)
        for platform in ('LINUX_X64', 'LINUX_ARM64', 'DARWIN_ARM64'):
            self.assertRegex(lib, f'(?m)^GATE_GITLEAKS_BIN_SHA256_{platform}=[0-9a-f]{{64}}$')
        # CI reads the release from mise.lock and the binary hash from gate-lib.
        self.assertNotIn(version, ci)

    def test_scanner_pins_live_in_mise_toml_and_mise_lock_only(self):
        toml = (SOURCE / '.mise.toml').read_text()
        lock = (SOURCE / 'mise.lock').read_text()
        self.assertFalse((SOURCE / 'scripts/security-tools.sh').exists())
        scripts = {rel: (SOURCE / rel).read_text() for rel in (
            'scripts/security-pre-commit.sh', 'scripts/security-pre-push.sh', '.github/workflows/ci.yml')}
        for tool in ('zizmor', 'osv-scanner'):
            with self.subTest(tool=tool):
                pins = re.findall(f'(?m)^{tool} = "([0-9][0-9.]*)"$', toml)
                self.assertEqual(len(pins), 1, pins)
                self.assertIn(f'[[tools.{tool}]]\nversion = "{pins[0]}"\n', lock)
                # No script carries a second version, release URL or download for the scanner.
                for rel, text in scripts.items():
                    self.assertNotIn(pins[0], text, rel)
                    self.assertNotIn(f'releases/download/v{pins[0]}', text, rel)
        # mise 2026.9.16 and later refuse to install osv-scanner while its lock entry carries
        # provenance.slsa subtables and its Aqua registry entry names no signer (.mise.toml says so).
        self.assertNotIn('provenance.slsa', lock)


class PlaywrightBrowserSkip(unittest.TestCase):
    """Setup skips the Chromium download exactly where Playwright reads its own opt-out as set."""

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        (self.bin / 'bash').symlink_to(shutil.which('bash'))
        self.calls = self.root / 'playwright-calls'
        self.mise_calls = self.root / 'mise-calls'
        # Setup runs Playwright from the pinned Node on PATH, never through mise.
        stub = self.bin / 'mise'
        stub.write_text('#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "$MISE_CALLS"\nexit 99\n')
        stub.chmod(0o755)
        playwright = self.root / 'node_modules/.bin/playwright'
        playwright.parent.mkdir(parents=True)
        playwright.write_text('#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "$PLAYWRIGHT_CALLS"\n')
        playwright.chmod(0o755)
        text = (SOURCE / 'scripts/setup-agent-environment.sh').read_text()
        start = text.index('skip_browser=')
        self.block = text[start:text.index('\nfi\n', start) + 4]
        self.assertIn('playwright install chromium', self.block)

    def run_block(self, value=None):
        env = {'PATH': str(self.bin), 'HOME': str(self.root), 'MISE_CALLS': str(self.mise_calls),
               'PLAYWRIGHT_CALLS': str(self.calls)}
        if value is not None:
            env['PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD'] = value
        result = subprocess.run([str(self.bin / 'bash'), '-c', 'set -euo pipefail\n' + self.block],
                                cwd=self.root, env=env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls.read_text().splitlines() if self.calls.exists() else []
        self.calls.unlink(missing_ok=True)
        self.assertFalse(self.mise_calls.exists())
        return calls, result.stderr

    def test_unset_or_off_values_install_chromium(self):
        for value in (None, '', '0', 'false'):
            with self.subTest(value=value):
                calls, stderr = self.run_block(value)
                self.assertEqual(calls, ['install chromium'])
                self.assertEqual(stderr, '')

    def test_set_values_skip_chromium_and_warn(self):
        for value in ('1', 'true', 'FALSE'):
            with self.subTest(value=value):
                calls, stderr = self.run_block(value)
                self.assertEqual(calls, [])
                self.assertIn(f'PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD={value}: Chromium not installed', stderr)


BROWSER_SCRIPTS = ('smoke:scenario-contract', 'check:updates', )


class GateBrowserSkip(unittest.TestCase):
    """The commit gate skips browser steps only for Playwright's opt-out outside CI."""

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        (self.bin / 'bash').symlink_to(shutil.which('bash'))
        text = (SOURCE / '.git-hooks/pre-commit').read_text()
        start = text.index('gate_browser=1')
        self.block = text[start:text.index('\n}\n', start) + 3]
        self.assertIn('chromium.launch()', self.block)

    def run_gate(self, launches, opt_out=None, ci=None):
        node = self.bin / 'node'
        node.write_text('#!/usr/bin/env bash\n' + ('exit 0\n' if launches else
                        'echo "browserType.launch: Executable does not exist" >&2\nexit 1\n'))
        node.chmod(0o755)
        env = {'PATH': str(self.bin), 'HOME': str(self.root)}
        if opt_out is not None:
            env['PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD'] = opt_out
        if ci is not None:
            env['CI'] = ci
        script = ('set -euo pipefail\nrun_step() { echo "ran: $1"; }\n' + self.block
                  + 'browser_step "smoke" true\nrun_step "tests" true\n')
        return subprocess.run([str(self.bin / 'bash'), '-c', script], cwd=self.root, env=env,
                              text=True, capture_output=True)

    def test_launchable_browser_runs_steps(self):
        for opt_out, ci in ((None, None), ('1', None), ('1', 'true')):
            with self.subTest(opt_out=opt_out, ci=ci):
                result = self.run_gate(True, opt_out, ci)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, 'ran: smoke\nran: tests\n')
                self.assertEqual(result.stderr, '')

    def test_opt_out_outside_ci_skips_browser_steps_with_warning(self):
        for value in ('1', 'true', 'FALSE'):
            with self.subTest(value=value):
                result = self.run_gate(False, value)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, 'ran: tests\n')
                self.assertIn(f'PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD={value} and Chromium cannot launch', result.stderr)
                self.assertIn('skipped: smoke', result.stderr)

    def test_missing_browser_fails_in_ci_or_without_opt_out(self):
        for opt_out, ci in (('1', 'true'), (None, None), ('', None), ('0', None), ('false', None)):
            with self.subTest(opt_out=opt_out, ci=ci):
                result = self.run_gate(False, opt_out, ci)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, '')
                self.assertIn('Chromium cannot launch: browserType.launch: Executable does not exist\n',
                              result.stderr)

    def test_real_probe_prints_the_error_message_not_a_node_frame(self):
        (self.bin / 'node').symlink_to(shutil.which('node'))
        env = {'PATH': str(self.bin), 'HOME': str(self.root), 'CI': 'true'}
        script = 'set -euo pipefail\nrun_step() { echo "ran: $1"; }\n' + self.block
        result = subprocess.run([str(self.bin / 'bash'), '-c', script], cwd=self.root, env=env,
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 1)
        line = next(l for l in result.stderr.splitlines() if 'Chromium cannot launch:' in l)
        self.assertIn("'playwright'", line)
        self.assertNotIn('node:internal', result.stderr)

    def test_gate_wires_browser_steps_and_warns_after_skips(self):
        text = (SOURCE / '.git-hooks/pre-commit').read_text()
        for script in BROWSER_SCRIPTS:
            lines = [l for l in text.splitlines() if f'npm run {script}' in l]
            self.assertEqual(len(lines), 1, script)
            self.assertTrue(lines[0].lstrip().startswith('browser_step '), lines[0])
        self.assertIn('((gate_browser)) || echo', text[text.index('browser_step() {'):])


def _bash() -> str:
    """A Bash >= 5 by absolute path, never chosen by the PATH under test."""
    found = subprocess.run(['bash', '-c', '(( BASH_VERSINFO[0] >= 5 )) && printf "%s" "$BASH"'],
                           text=True, capture_output=True)
    if found.returncode != 0 or not os.path.isabs(found.stdout):
        raise AssertionError('Bash >= 5 is required')
    return found.stdout


def _printf_q(text: str) -> str:
    """`text` as Bash's printf %q writes it, whatever characters it holds."""
    return subprocess.run([_bash(), '-c', 'printf %q "$1"', '_', text], text=True,
                          capture_output=True, check=True).stdout


def _fixture_path(*first):
    """`first`, then the directories of any rm wrapper ahead of the system one (a hosted session's
    rm guard), then the system directories."""
    system = ('/usr/bin', '/bin')
    guards = [str(path.parent) for path in tool_chain('rm') if str(path.parent) not in system]
    return os.pathsep.join([*map(str, first), *guards, *system])


class PinnedToolsSetup(unittest.TestCase):
    """Setup runs mise only to install, records each tool's install directory and prints one PATH line."""

    def fixture(self, platforms, tools=None, repo='repo'):
        """A checkout pinning `tools` (default: only uv), with mise.lock builds for `platforms`, a mise
        that answers only setup's install-time calls and a Python bootstrap (repo-python.sh) that logs
        each run. `tools` maps each pinned tool, in .mise.toml order, to its version and the commands
        its install directory holds, each to the version line it prints."""
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        tmp = Path(scratch.name).resolve()
        root = tmp / repo
        (root / 'scripts').mkdir(parents=True)
        (root / 'gate').mkdir()
        for rel in ('scripts/setup-agent-environment.sh', 'gate/gate-lib.sh'):
            shutil.copy2(SOURCE / rel, root / rel)
        tools = tools or {'uv': ('0.12.22', {'uv': 'uv 0.12.22 (fixture 2026-01-01)'})}
        toml = '[tools]\n' + ''.join(f'{tool} = "{version}"\n' for tool, (version, _) in tools.items())
        lock = '\n'.join(f'[[tools.{tool}]]\nversion = "{version}"\nbackend = "aqua:fixture/{tool}"\n' +
                         ''.join(f'\n[tools.{tool}."platforms.{platform}"]\nurl = "https://example.invalid/{tool}"\n'
                                 for platform in platforms)
                         for tool, (version, _) in tools.items())
        (root / '.mise.toml').write_text(toml)
        (root / 'mise.lock').write_text(lock)
        hooks_log = tmp / 'repo-python.log'
        (root / 'scripts' / 'repo-python.sh').write_text(f'#!/usr/bin/env bash\necho "$*" >> "{hooks_log}"\n')
        # mise's data directory, whose name holds a space, so every refusal that names an install path is
        # checked escaped. Each pinned tool's install directory, as mise bin-paths reports it, lies under it.
        data = tmp / 'mise data'
        dirs = {}
        for tool, (version, commands) in tools.items():
            dirs[tool] = data / 'installs' / tool / version / 'bin'
            dirs[tool].mkdir(parents=True)
            for name, output in commands.items():
                (dirs[tool] / name).write_text(f'#!/usr/bin/env bash\necho "{output}"\n')
                (dirs[tool] / name).chmod(0o755)
        # mise answers only setup's install-time calls; anything else (exec, where, shims) is refused.
        bin_dir = tmp / 'bin'
        bin_dir.mkdir()
        (bin_dir / 'mise').write_text('#!' + sys.executable + '\n' +
                                      'import json,os,sys\n'
                                      'args=sys.argv[1:]\n'
                                      'with open(os.environ["FIXTURE_MISE_LOG"],"a") as log: log.write(json.dumps(args)+"\\n")\n'
                                      'if args[:1]==["bin-paths"]: print(json.loads(os.environ["FIXTURE_BIN_PATHS"])[args[1]])\n'
                                      'elif args[:1] not in (["trust"],["install"],["--version"]): sys.exit(99)\n')
        (bin_dir / 'mise').chmod(0o755)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(('GIT_', 'MISE_', 'PLAYWRIGHT_', 'PYTHON', 'XDG_'))}
        env_file = tmp / 'session-env.sh'
        # MISE_DATA_DIR is the fixture's data directory, so each install directory is under its installs/.
        env.update(HOME=str(tmp), MISE_DATA_DIR=str(data), PATH=_fixture_path(bin_dir), GIT_CONFIG_GLOBAL='/dev/null',
                   GIT_CONFIG_NOSYSTEM='1', CLAUDE_ENV_FILE=str(env_file), PYTHONDONTWRITEBYTECODE='1',
                   FIXTURE_MISE_LOG=str(tmp / 'mise.jsonl'),
                   FIXTURE_BIN_PATHS=json.dumps({tool: str(path) for tool, path in dirs.items()}))
        subprocess.run(['git', 'init', '-q', str(root)], env=env, check=True)
        digest = hashlib.sha256(toml.encode() + lock.encode()).hexdigest()
        return dict(tmp=tmp, root=root, env=env, env_file=env_file, data=data, installed=dirs.get('uv'), dirs=dirs,
                    toml=toml, lock=lock, record=root / '.git' / 'pinned-tools' / digest,
                    hooks_log=hooks_log, mise_log=tmp / 'mise.jsonl',
                    command=[_bash(), str(root / 'scripts' / 'setup-agent-environment.sh')])

    def test_setup_records_pinned_tools_and_prints_one_path_line(self):
        f = self.fixture(('linux-x64', 'linux-arm64', 'macos-arm64'))
        root, installed = f['root'], f['installed']
        for _ in range(2):
            result = subprocess.run(f['command'], env=f['env'], text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f'export PATH="{installed}:$PATH"', result.stdout.splitlines())
        record = f['record']
        self.assertEqual(record.read_text(), f'{installed}\n')
        self.assertEqual(stat.S_IMODE(record.stat().st_mode), 0o600)
        # One guarded line however often setup runs.
        self.assertEqual(f['env_file'].read_text(), f'case ":$PATH:" in *":{installed}:"*) ;; '
                                                    f'*) export PATH="{installed}:$PATH" ;; esac\n')
        calls = [json.loads(line) for line in f['mise_log'].read_text().splitlines()]
        self.assertEqual([call for call in calls if call != ['--version']],
                         [['trust', str(root / '.mise.toml')], ['install', '--locked'], ['bin-paths', 'uv']] * 2)
        # Hooks are installed before any mise call and verified after the install.
        self.assertEqual([line.split()[1] for line in f['hooks_log'].read_text().splitlines()],
                         ['install', 'verify'] * 2)

    def test_setup_refuses_and_removes_a_record_the_gate_would_refuse(self):
        # Each tool passes in its own install directory, but uv's also holds another node and is recorded
        # first, so the gate would run that node.
        f = self.fixture(('linux-x64', 'linux-arm64', 'macos-arm64'), {
            'uv': ('0.12.22', {'uv': 'uv 0.12.22 (fixture 2026-01-01)', 'node': 'v20.0.0'}),
            'node': ('24.22.2', {'node': 'v24.22.2'}),
        })
        result = subprocess.run(f['command'], env=f['env'], text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        # The install path holds a space, which the refusal prints escaped.
        escaped = str(f['dirs']['uv'] / 'node').replace(' ', '\\ ')
        self.assertIn(f"{escaped} reports node 20.0.0, but mise.lock pins node 24.22.2", result.stderr)
        # Setup is already running: each refusal names what to change before it runs again.
        fix = ('(in the record setup just wrote). Fix: remove the tool copy named on the refusal line from the '
               'install directory that holds it, then rerun bash scripts/setup-agent-environment.sh')
        self.assertIn(f'but mise.lock pins node 24.22.2. {fix}', result.stderr)
        self.assertIn(f'removed the record the gate would refuse for the reason above. {fix}', result.stderr)
        self.assertNotIn('Fix: bash scripts/setup-agent-environment.sh', result.stderr)
        self.assertFalse(f['record'].exists())
        self.assertFalse(f['env_file'].exists())
        self.assertNotIn('export PATH=', result.stdout)

    def test_setup_refuses_to_record_no_pinned_tools(self):
        # No tool in mise.lock has a build for this platform: nothing would go first on PATH.
        f = self.fixture(())
        result = subprocess.run(f['command'], env=f['env'], text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('no pinned tool in mise.lock has a', result.stderr)
        self.assertRegex(result.stderr, r"Fix: add [a-z0-9-]+ to lockfile_platforms in \.mise\.toml, run 'mise lock'")
        self.assertFalse((f['root'] / '.git' / 'pinned-tools').exists())
        self.assertFalse(f['env_file'].exists())
        self.assertNotIn('export PATH=', result.stdout)

    def test_each_setup_refusal_names_a_fix_other_than_rerunning_setup(self):
        """The checkout and install paths hold a space, so each path a refusal names is checked escaped
        (delete %q and the outside-installs '%q is outside' included)."""
        platforms = ('linux-x64', 'linux-arm64', 'macos-arm64')

        def q(path):
            """`path` as printf %q prints it: these fixture paths hold no character but a space to escape."""
            return str(path).replace(' ', '\\ ')

        def unsupported_host(f):
            # uname reports a platform mise.lock has no builds for.
            uname = f['tmp'] / 'bin' / 'uname'
            uname.write_text('#!/usr/bin/env bash\n[[ "$1" == -s ]] && echo FreeBSD || echo amd64\n')
            uname.chmod(0o755)
            return ('✗ setup has no platform for FreeBSD amd64. Fix: run setup on linux-x64, linux-arm64 or '
                    'macos-arm64; to support this platform, add it to this case in scripts/setup-agent-environment.sh, '
                    'to lockfile_platforms in .mise.toml (then mise lock) and to gate__verify_gitleaks_bin\'s '
                    'GATE_GITLEAKS_BIN_SHA256_* hashes in gate/gate-lib.sh')

        def no_tools(f):
            # The checkout's name holds a space, which the Fix: prints escaped.
            (f['root'] / '.mise.toml').write_text('[tools]\n')
            escaped = str(f['root']).replace(' ', '\\ ')
            return ('✗ .mise.toml names no tools. Fix: list each pinned tool as name = "version" under a [tools] '
                    f"header in .mise.toml (git -C {escaped} diff -- .mise.toml shows local edits)")

        def missing_bin_directory(f):
            # mise bin-paths names a directory the install lacks: a broken install, which a reinstall repairs.
            missing = f['data'] / 'installs' / 'uv' / '0.12.22' / 'gone'
            f['env']['FIXTURE_BIN_PATHS'] = json.dumps({'uv': str(missing)})
            return (f"✗ pinned tools: install directory {q(missing)} is not an existing absolute directory. "
                    '(uv@0.12.22, as mise bin-paths printed it). Fix: delete '
                    f"{q(f['data'] / 'installs' / 'uv' / '0.12.22')}, then rerun bash scripts/setup-agent-environment.sh, "
                    'which reinstalls uv@0.12.22')

        def no_executable_in_spaced_directory(f):
            # The listed directory's name holds a space, which the refusal prints escaped.
            spaced = f['data'] / 'installs' / 'uv' / '0.12.22' / 'b in'
            spaced.mkdir()
            f['env']['FIXTURE_BIN_PATHS'] = json.dumps({'uv': str(spaced)})
            return (f"✗ no executable uv in the uv@0.12.22 install directories: {q(spaced)}. Fix: delete "
                    f"{q(f['data'] / 'installs' / 'uv' / '0.12.22')}, then rerun bash scripts/setup-agent-environment.sh, "
                    'which reinstalls uv@0.12.22')

        def unfit_directory(f):
            evil = f['tmp'] / 'evil:'
            evil.mkdir()
            f['env']['FIXTURE_BIN_PATHS'] = json.dumps({'uv': str(evil)})
            return (f"install directory {evil} holds a character PATH or the export line cannot carry. "
                    '(uv@0.12.22, as mise bin-paths printed it). Fix: point MISE_DATA_DIR at a plain absolute '
                    'directory that is not a shims directory, then rerun bash scripts/setup-agent-environment.sh')

        # The exact version root to delete, never its bin subdirectory, so a rerun reinstalls it.
        reinstall = ("Fix: delete {}, then rerun bash scripts/setup-agent-environment.sh, "
                     'which reinstalls uv@0.12.22')

        def no_executable(f):
            (f['installed'] / 'uv').unlink()
            return (f"✗ no executable uv in the uv@0.12.22 install directories: {q(f['installed'])}. "
                    + reinstall.format(q(f['data'] / 'installs' / 'uv' / '0.12.22')))

        def wrong_version(f):
            (f['installed'] / 'uv').write_text('#!/usr/bin/env bash\necho "uv 0.12.21 (fixture 2026-01-01)"\n')
            return (f"✗ pinned tools: {q(f['installed'] / 'uv')} reports uv 0.12.21, but mise.lock pins uv 0.12.22. "
                    '(the uv@0.12.22 install). ' + reinstall.format(q(f['data'] / 'installs' / 'uv' / '0.12.22')))

        def linked_root(f):
            # mise link made the version root a link to an install elsewhere: remove the link, never delete
            # through it.
            root_dir = f['data'] / 'installs' / 'uv' / '0.12.22'
            target = f['tmp'] / 'linked-uv'
            root_dir.rename(target)
            root_dir.symlink_to(target)
            (f['installed'] / 'uv').write_text('#!/usr/bin/env bash\necho "uv 0.12.21 (fixture 2026-01-01)"\n')
            return (f"(the uv@0.12.22 install). Fix: remove the link {q(root_dir)} (not its target), then rerun "
                    'bash scripts/setup-agent-environment.sh, which reinstalls uv@0.12.22')

        def outside_installs(f):
            # mise installed into a data directory other than the one setup reads: nothing safe to delete.
            (f['installed'] / 'uv').write_text('#!/usr/bin/env bash\necho "uv 0.12.21 (fixture 2026-01-01)"\n')
            other = f['tmp'] / 'other data'
            f['env']['MISE_DATA_DIR'] = str(other)
            return (f"(the uv@0.12.22 install). Fix: {q(f['installed'] / 'uv')} is outside "
                    f"{q(other / 'installs' / 'uv' / '0.12.22')}, the "
                    'uv@0.12.22 install directory under the data directory setup reads (MISE_DATA_DIR, else '
                    'XDG_DATA_HOME/mise, else ~/.local/share/mise); set MISE_DATA_DIR to the data directory mise '
                    'installs into, then rerun bash scripts/setup-agent-environment.sh')

        def relative_mise_data_dir(f, existing):
            # mise prints bin paths under a relative MISE_DATA_DIR relative too. A reinstall would recreate
            # the directory just as relative, so the Fix is the data directory, never a delete that loops.
            f['env']['MISE_DATA_DIR'] = 'data'
            relative = 'data/installs/uv/0.12.22/bin'
            if existing:
                (f['root'] / relative).mkdir(parents=True)
                shutil.copy2(f['installed'] / 'uv', f['root'] / relative / 'uv')
            f['env']['FIXTURE_BIN_PATHS'] = json.dumps({'uv': relative})
            return (f"✗ pinned tools: install directory {relative} is not an existing absolute directory. "
                    '(uv@0.12.22, as mise bin-paths printed it). Fix: point MISE_DATA_DIR at a plain absolute '
                    'directory that is not a shims directory, then rerun bash scripts/setup-agent-environment.sh')

        def relative_mise_data_dir_missing(f):
            return relative_mise_data_dir(f, existing=False)

        def relative_mise_data_dir_existing(f):
            return relative_mise_data_dir(f, existing=True)

        def unwritable_record(f):
            records = f['record'].parent
            records.write_text('not a directory\n')
            return (f"✗ pinned tools: cannot write {f['record']}. Fix: make {records} a writable directory, "
                    'then rerun the command that printed this')

        def gitleaks_mismatch(f):
            # A gitleaks that reports the pinned release but is not its bytes: while the pin and gate-lib's
            # hashes disagree, a reinstall only brings the same refused release back, so that comes first.
            return ('release binary. (the gitleaks@8.24.2 install). Fix: first make the gitleaks pin in .mise.toml '
                    'and mise.lock agree with GATE_GITLEAKS_VERSION and its GATE_GITLEAKS_BIN_SHA256_* hashes in '
                    'gate/gate-lib.sh; if they already agree, delete '
                    f"{q(f['data'] / 'installs' / 'gitleaks' / '8.24.2')}, then rerun bash "
                    'scripts/setup-agent-environment.sh, which reinstalls gitleaks@8.24.2')

        gitleaks = {'gitleaks': ('8.24.2', {'gitleaks': '8.24.2'})}
        for refuse, extra in ((unsupported_host, {}), (no_tools, {'repo': 'a repo'}), (unfit_directory, {}),
                              (missing_bin_directory, {}), (no_executable, {}),
                              (no_executable_in_spaced_directory, {}), (wrong_version, {}), (linked_root, {}),
                              (outside_installs, {}), (relative_mise_data_dir_missing, {}),
                              (relative_mise_data_dir_existing, {}), (unwritable_record, {}),
                              (gitleaks_mismatch, {'tools': gitleaks})):
            with self.subTest(refusal=refuse.__name__):
                f = self.fixture(platforms, **extra)
                fix = refuse(f)
                result = subprocess.run(f['command'], env=f['env'], text=True, capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                # Each Fix: in full, to the end of its line.
                self.assertIn(f'{fix}\n', result.stderr)
                self.assertNotIn('Fix: bash scripts/setup-agent-environment.sh', result.stderr)
                if refuse in (linked_root, relative_mise_data_dir_missing, relative_mise_data_dir_existing):
                    self.assertNotIn('Fix: delete', result.stderr)
                self.assertFalse(f['env_file'].exists())
                self.assertNotIn('export PATH=', result.stdout)

    def run_bytes(self, f, **env):
        """Run setup reading bytes, decoded without newline translation, so a raw carriage return stays
        visible."""
        result = subprocess.run(f['command'], env=dict(f['env'], **env), capture_output=True)
        return result.returncode, result.stdout.decode(), result.stderr.decode()

    def test_setup_prints_a_tool_without_this_platforms_build_escaped(self):
        # A tool .mise.toml names and mise.lock pins with no build for this platform is skipped with a
        # bullet. Its name and version come from those files, so a control character in either prints
        # escaped and cannot rewrite the line.
        f = self.fixture(('linux-x64', 'linux-arm64', 'macos-arm64'))
        name, version = 'x\x1b[2K\rok', '1\x1b[2K\r2'
        (f['root'] / '.mise.toml').write_text(f['toml'] + f'"{name}" = "1"\n')
        (f['root'] / 'mise.lock').write_text(f['lock'] + f'\n[[tools."{name}"]]\nversion = "{version}"\n')
        code, stdout, stderr = self.run_bytes(f)
        self.assertEqual(code, 0, stderr)
        platform = re.search(r'has no (\S+) build', stdout)
        self.assertTrue(platform, stdout)
        self.assertIn(f'• {_printf_q(name)} {_printf_q(version)}: mise.lock has no {platform[1]} build; not '
                      'installed on this host', stdout.split('\n'))
        self.assertNotIn('\x1b', stdout)
        self.assertNotIn('\r', stdout)

    def test_setup_refusals_print_a_locked_version_escaped(self):
        # TOML strings may hold C1 controls, so a version such as 0.12.22<U+009B>2K parses and could reach
        # setup's refusals once mise installed it. Each one names the tool and version escaped.
        version = '0.12.22\u009b2K'
        label = f'uv@{_printf_q(version)}'
        rerun = 'then rerun bash scripts/setup-agent-environment.sh'
        for name in ('elsewhere', 'listed', 'missing', 'linked', 'empty'):
            with self.subTest(name):
                f = self.fixture(('linux-x64', 'linux-arm64', 'macos-arm64'))
                (f['root'] / 'mise.lock').write_text(
                    f['lock'].replace('version = "0.12.22"', f'version = "{version}"'), encoding='utf-8')
                own = f['data'] / 'installs' / 'uv' / version
                env = {}
                if name == 'elsewhere':
                    # The uv mise lists reports 0.12.22 and lies outside the locked version's root.
                    found = f['installed'] / 'uv'
                    expected = (f'but mise.lock pins uv {_printf_q(version)}. (the {label} install). Fix: '
                                f'{_printf_q(str(found))} is outside {_printf_q(str(own))}, the {label} install '
                                'directory under the data directory setup reads')
                elif name == 'listed':
                    # mise lists an install directory under the locked version's root, which holds the C1 byte.
                    (own / 'bin').mkdir(parents=True)
                    env['FIXTURE_BIN_PATHS'] = json.dumps({'uv': str(own / 'bin')})
                    expected = f'({label}, as mise bin-paths printed it). Fix: point MISE_DATA_DIR'
                elif name == 'missing':
                    # A listed absolute directory that does not exist gets the reinstall fix.
                    env['FIXTURE_BIN_PATHS'] = json.dumps({'uv': str(own / 'bin')})
                    expected = (f'({label}, as mise bin-paths printed it). Fix: delete {_printf_q(str(own))}, '
                                f'{rerun}, which reinstalls {label}')
                elif name == 'linked':
                    # The locked version's root is a link (mise link), and the directory listed under it is
                    # missing: the fix unlinks it.
                    target = f['data'] / 'target'
                    target.mkdir()
                    own.symlink_to(target)
                    env['FIXTURE_BIN_PATHS'] = json.dumps({'uv': str(own / 'bin')})
                    expected = (f'({label}, as mise bin-paths printed it). Fix: remove the link '
                                f'{_printf_q(str(own))} (not its target), {rerun}, which reinstalls {label}')
                else:
                    # A listed directory that holds no uv.
                    empty = f['data'] / 'empty'
                    empty.mkdir()
                    env['FIXTURE_BIN_PATHS'] = json.dumps({'uv': str(empty)})
                    expected = (f'✗ no executable uv in the {label} install directories: {_printf_q(str(empty))}. '
                                f'Fix: {_printf_q(str(empty))} is outside {_printf_q(str(own))}, the {label} '
                                'install directory')
                code, stdout, stderr = self.run_bytes(f, **env)
                self.assertNotEqual(code, 0, stdout)
                self.assertIn(expected, stderr)
                self.assertNotIn('\u009b', stderr)
                # The rewritten pins name another record path; setup writes no record at all.
                self.assertEqual(list((f['root'] / '.git' / 'pinned-tools').glob('*')), [])

    def test_setup_refusals_print_a_tool_name_escaped(self):
        # A tool's name comes from .mise.toml, so a control character in it prints escaped on each refusal
        # that names it: no lock entry, no executable in its install directories, and no version check.
        name = 'x\x1b[2K\rok'
        platforms = ('linux-x64', 'linux-arm64', 'macos-arm64')
        builds = ''.join(f'\n[tools."{name}"."platforms.{platform}"]\nurl = "https://example.invalid/x"\n'
                         for platform in platforms)
        for route in ('unlocked', 'no executable', 'no version check'):
            with self.subTest(route):
                f = self.fixture(platforms)
                (f['root'] / '.mise.toml').write_text(f['toml'] + f'"{name}" = "1"\n')
                env = {}
                if route == 'unlocked':
                    expected = (f'✗ pinned tools: mise.lock must hold exactly one entry for {_printf_q(name)} '
                                "(found: none). Fix: edit the pin in .mise.toml, run 'mise lock', then rerun "
                                'repository setup')
                else:
                    (f['root'] / 'mise.lock').write_text(f['lock'] + f'\n[[tools."{name}"]]\nversion = "1"\n' + builds)
                    # mise lists a directory outside the tool's own install directory, whose name holds the
                    # control characters and so would be refused before anything in it is looked at.
                    own = f['data'] / 'installs' / name / '1'
                    listed = f['data'] / 'listed'
                    listed.mkdir()
                    env['FIXTURE_BIN_PATHS'] = json.dumps({'uv': str(f['installed']), name: str(listed)})
                    label = f'{_printf_q(name)}@1'
                    if route == 'no executable':
                        expected = (f'✗ no executable {_printf_q(name)} in the {label} install directories: '
                                    f'{_printf_q(str(listed))}. Fix: {_printf_q(str(listed))} is outside '
                                    f'{_printf_q(str(own))}, the {label} install directory')
                    else:
                        # An executable of this name is there, but gate-lib reads no version report for it.
                        (listed / name).write_text('#!/usr/bin/env bash\necho 1\n')
                        (listed / name).chmod(0o755)
                        expected = (f'✗ pinned tools: no version check for {_printf_q(name)}. Fix: add a pattern '
                                    f'for {_printf_q(name)} to gate__reported_version in gate/gate-lib.sh')
                code, stdout, stderr = self.run_bytes(f, **env)
                self.assertNotEqual(code, 0, stdout)
                self.assertIn(expected, stderr)
                self.assertNotIn('\x1b', stderr)
                self.assertNotIn('\r', stderr)
                # The rewritten pins name another record path; setup writes no record at all.
                self.assertEqual(list((f['root'] / '.git' / 'pinned-tools').glob('*')), [])

    def test_setup_refuses_shims_and_tilde_entries_before_anything_on_path_runs(self):
        f = self.fixture(('linux-x64', 'linux-arm64', 'macos-arm64'))
        tmp = f['tmp']
        log = tmp / 'ran.log'
        # Every command setup could find first is a logging stub, git included; none may run.
        stub = f'#!{_bash()}\necho "$0 $*" >> "{log}"\nexit 99\n'
        shims = tmp / 'data' / 'mise' / 'shims'
        own_data = tmp / '.mise'
        stubs = tmp / 'stubs'
        for directory in (shims, own_data / 'shims', stubs):
            directory.mkdir(parents=True)
            for name in ('git', 'env', 'dirname', 'cat', 'python3', 'uname', 'mise', 'curl', 'mktemp', 'grep', 'awk'):
                (directory / name).write_text(stub)
                (directory / name).chmod(0o755)
        link = tmp / 'tools-link'
        link.symlink_to(shims)
        own = {'MISE_DATA_DIR': str(own_data)}
        cases = [(str(shims), f'PATH holds the shims directory {shims}', {}),
                 (str(link), f'PATH holds the shims directory {link}', {}),
                 (str(own_data / 'shims'), f'PATH holds the shims directory {own_data / "shims"}', own),
                 (f'/tmp/a\nb:{shims}', f'PATH holds the shims directory {shims}', {}),
                 ('~/.mise/shims', 'PATH entry \\~/.mise/shims starts with ~, which only Bash expands', own)]
        for entry, message, extra in cases:
            with self.subTest(entry=entry):
                env = dict(f['env'], PATH=f'{entry}:{stubs}', **extra)
                result = subprocess.run(f['command'], env=env, text=True, capture_output=True)
                self.assertNotEqual(result.returncode, 0, entry)
                self.assertIn(message, result.stderr)
                self.assertNotIn('command not found', result.stderr)
        self.assertFalse(log.exists())
        self.assertFalse(f['hooks_log'].exists())
        self.assertFalse(f['mise_log'].exists())


if __name__ == '__main__':
    unittest.main()
