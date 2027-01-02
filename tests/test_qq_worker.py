import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

from stickercarry.qq_bridge import QQBridge


ROOT = Path(__file__).resolve().parents[1]
NODE_NAME = "node.exe" if os.name == "nt" else "node"
NODE = next((path for path in (
    shutil.which(NODE_NAME), ROOT / "runtime" / "qq" / NODE_NAME,
    ROOT / "stickercarry" / "runtime" / "qq" / NODE_NAME,
) if path and Path(path).is_file()), None)


@unittest.skipUnless(NODE, "install Node.js or build the QQ runtime")
class QQWorkerTests(unittest.TestCase):
    def test_worker_can_retry_when_a_native_session_stalls_after_scanning(self):
        with tempfile.TemporaryDirectory() as temporary:
            runtime = Path(temporary) / "runtime"
            loader = runtime / "napuketto" / "loader"
            loader.mkdir(parents=True)
            shutil.copy2(NODE, runtime / NODE_NAME)
            worker = (ROOT / "qq_worker" / "worker.cjs").read_text(encoding="utf-8")
            self.assertIn("25_000", worker)
            self.assertIn("35_000", worker)
            (runtime / "worker.cjs").write_text(worker.replace("25_000", "250").replace("35_000", "250"), encoding="utf-8")
            (loader / "index.mjs").write_text("""
import {spawn} from 'node:child_process';
export async function resolveQqFiles() { return {version: '9.9.38-55723', source: 'cached'}; }
let starts = 0;
export async function launchSelfHost({cwd}) {
    const step = starts++ === 0 ? 'activate' : 'ready';
    const child = spawn(process.execPath, ['-e', `
        process.stdout.write('QQWX ' + JSON.stringify({status: {
            state: 'authenticating', step: '${step}', scanned: true,
        }}) + String.fromCharCode(10));
        setInterval(() => {}, 1000);
    `], {cwd, stdio: ['pipe', 'pipe', 'ignore']});
    return {child};
}
""", encoding="utf-8")
            bridge = QQBridge(runtime, Path(temporary) / "state")
            self.addCleanup(bridge.close)
            try:
                for code in ("qq_session_activation_timeout", "qq_service_ready_timeout"):
                    status = bridge.login(start=True)
                    deadline = time.monotonic() + 6
                    while status["state"] != "error" and time.monotonic() < deadline:
                        time.sleep(.05)
                        status = bridge.login()
                    self.assertEqual(status.get("code"), code)
            finally:
                bridge.close()

    def test_host_distinguishes_login_failure_from_scan_and_confirmation_timeouts(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            kernel = root / "napuketto" / "kernel"
            kernel.mkdir(parents=True)
            shutil.copy2(ROOT / "qq_worker" / "host.cjs", root / "host.cjs")
            (kernel / "index.mjs").write_text("""
export function prepareSelfHost() {
    return {
        resolveAppid: () => 1,
        createCore: () => ({
            attach: () => ({}),
            core: {async login({onLoginProgress, qrScanTimeoutMs}) {
                if (qrScanTimeoutMs !== 45000) process.exit(2);
                const [scanned, timedOut] = process.argv.slice(2).map(value => value === 'True');
                if (scanned) onLoginProgress({state: 'scanned'});
                onLoginProgress({state: 'failed', timedOut});
                setImmediate(() => process.exit(0));
                throw new Error('fixture sign-in error');
            }},
        }),
    };
}
""", encoding="utf-8")
            for scanned, timed_out, code in (
                (True, False, "qq_login_failed"), (False, True, "qq_scan_timeout"),
                (True, True, "qq_confirm_timeout"),
            ):
                with self.subTest(code=code):
                    command = [str(NODE), str(root / "host.cjs"), str(scanned), str(timed_out)]
                    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                          stderr=subprocess.PIPE) as host:
                        try:
                            self.assertEqual(host.wait(timeout=8), 0, host.stderr.read())
                            states = [json.loads(line[5:])["status"] for line in host.stdout
                                      if line.startswith(b"QQWX ")]
                        finally:
                            if host.poll() is None:
                                host.kill()
                    self.assertEqual(states[-1], {
                        "state": "error", "scanned": scanned, "code": code, "step": "login",
                    })

    def test_worker_starts_host_with_a_local_component_and_reports_download_errors(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            runtime = root / "runtime"
            loader = runtime / "napuketto" / "loader"
            loader.mkdir(parents=True)
            shutil.copy2(NODE, runtime / NODE_NAME)
            shutil.copy2(ROOT / "qq_worker" / "worker.cjs", runtime / "worker.cjs")
            (loader / "index.mjs").write_text("""
import { spawn } from 'node:child_process';
import { basename } from 'node:path';
export async function resolveQqFiles({dataRoot}) {
    if (basename(dataRoot) !== 'napuketto') throw new Error('unexpected data root');
    return {version: '9.9.35-52892', source: 'local'};
}
export async function launchSelfHost({cwd}) {
    const child = spawn(process.execPath, ['-e', `
        process.stdout.write('QQWX ' + JSON.stringify({status: {
            state: 'awaiting_scan', qr: 'fixture', image: 'data:image/png;base64,AA',
        }}) + String.fromCharCode(10));
        process.stdin.resume();
    `], {cwd, stdio: ['pipe', 'pipe', 'ignore']});
    return {child};
}
""", encoding="utf-8")

            def login(state_dir):
                bridge = QQBridge(runtime, root / state_dir)
                try:
                    result = bridge.login(start=True)
                    deadline = time.monotonic() + 6
                    while result["state"] in {"starting", "preparing"} and time.monotonic() < deadline:
                        time.sleep(0.05)
                        result = bridge.login()
                    return result
                finally:
                    bridge.close()

            state = login("local")
            self.assertEqual(state["state"], "awaiting_scan", state)
            self.assertEqual(state["qr"], "fixture")
            (loader / "index.mjs").write_text("""
export async function resolveQqFiles() { throw new Error('no installed QQ'); }
export async function ensureQqFiles({onStage}) {
    onStage('Downloading official QQ');
    throw new Error('HTTP 403');
}
""", encoding="utf-8")
            self.assertEqual(login("download"), {"state": "error", "code": "qq_download_http_403"})
