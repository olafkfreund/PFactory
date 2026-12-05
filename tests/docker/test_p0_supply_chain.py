"""P0.7 / P0.8 / P0.9 / P0.10 — supply-chain hardening:
digest pinning, Trivy scan, SBOM attestation, cosign signing."""

import json
import os
import subprocess

import pytest

from tests.docker.helpers import DOCKERFILE_PATH, REPO_ROOT, docker_run

IN_CI = os.environ.get("CI", "").lower() == "true"


def _findings(report: dict, what: str) -> list:
    """HIGH/CRITICAL vulnerabilities in a Trivy report, having first proved it read something.

    A Trivy run that matches nothing -- a renamed lockfile, a wrong path, an
    image whose package manifests never reached a scannable layer -- exits 0
    with an empty ``Results`` and therefore zero vulnerabilities. That is
    byte-identical to a genuinely clean scan, so the gate cannot tell "no
    vulnerabilities" from "no scan" (PFactory#595).

    The package count is what separates them. Measured against trivy 0.74.0:

        real package-lock.json      rc=0  Results=1  pkgs=335
        the same file renamed       rc=0  Results=0  pkgs=0
        an empty directory          rc=0  Results=0  pkgs=0
        alpine:3.19 image scan      rc=0  Results=1  pkgs=15

    ``Packages`` is populated without ``--list-all-pkgs`` for both ``fs`` and
    ``image``, so asserting on it costs nothing and does not weaken the
    vulnerability assertion that follows.
    """
    results = report.get("Results") or []
    assert results, (
        f"Trivy returned no Results for {what}. It exited 0 having scanned "
        "nothing, which is not the same as finding nothing."
    )
    packages = sum(len(t.get("Packages") or []) for t in results)
    assert packages > 0, (
        f"Trivy resolved 0 packages for {what} across {len(results)} result(s). "
        "A scan that examined no packages cannot evidence the absence of "
        "vulnerabilities in them."
    )
    return [v for t in results for v in (t.get("Vulnerabilities") or [])]


@pytest.mark.docker
def test_base_images_pinned_by_digest() -> None:
    """P0.7 — every `FROM` line uses `@sha256:...`, not a floating tag."""
    content = DOCKERFILE_PATH.read_text()
    from_lines = [
        line.strip() for line in content.splitlines()
        if line.strip().upper().startswith("FROM ")
    ]
    assert from_lines, "no FROM lines found in Dockerfile"
    for line in from_lines:
        assert "@sha256:" in line, \
            f"FROM line is not digest-pinned: {line!r}"


@pytest.mark.docker
@pytest.mark.slow
@pytest.mark.skipif(not IN_CI, reason="Trivy scan enforced only in CI (needs trivy CLI on PATH)")
def test_trivy_no_high_critical(built_image: str) -> None:
    """P0.8 — Trivy scan reports zero *fixable* HIGH/CRITICAL vulnerabilities.

    `--ignore-unfixed` gates only on CVEs with an upstream patch; base digest
    bumps plus the explicit floors in the daily-refreshed `apk add` layer clear
    every fixable HIGH/CRITICAL (#733). An
    unfixable finding isn't actionable here and must not wedge CI.
    """
    result = subprocess.run(
        ["trivy", "image", "--severity", "HIGH,CRITICAL", "--ignore-unfixed",
         "--format", "json", built_image],
        capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, f"trivy failed: {result.stderr}"
    report = json.loads(result.stdout)
    findings = _findings(report, "the runtime image")
    assert not findings, (
        f"Trivy found {len(findings)} HIGH/CRITICAL vulns: "
        f"{[(v.get('VulnerabilityID'), v.get('Severity')) for v in findings[:5]]}"
    )


@pytest.mark.docker
@pytest.mark.slow
@pytest.mark.skipif(
    not IN_CI, reason="Trivy scan enforced only in CI (needs trivy CLI on PATH)"
)
def test_frontend_lockfile_no_high_critical() -> None:
    """P0.8b — the shipped frontend's dependencies carry no fixable HIGH/CRITICAL.

    **The blind spot this closes, and why the image scan above cannot.** The
    frontend is built in a separate stage and only the *built assets* are copied
    into the runtime image, so ``node_modules`` — and every package manifest in
    it — never reaches a layer Trivy can see. ``test_trivy_no_high_critical``
    therefore returns green while vulnerable JavaScript is bundled into what
    browsers actually execute. Scanning the lockfile directly covers the
    dependencies that reach users.

    This is a structural consequence of multi-stage builds, not a Trivy
    misconfiguration, so every service with a bundled frontend needs it.

    **It is not hypothetical (Factory#386).** ``GHSA-qwww-vcr4-c8h2`` (HIGH, in
    ``react-router`` 7.18.x) published on 2026-07-24 and turned AIFactory red
    within two days, because AIFactory had this test. This repo carried the
    identical vulnerable dependency and stayed green, and nobody found out until
    someone happened to look. The finding was invisible in two of three services.

    Same ``--ignore-unfixed`` policy as the image scan: gate on what upstream has
    patched, and never wedge CI on something nobody can act on.
    """
    result = subprocess.run(
        [
            "trivy",
            "fs",
            "--scanners",
            "vuln",
            "--severity",
            "HIGH,CRITICAL",
            "--ignore-unfixed",
            "--format",
            "json",
            str(REPO_ROOT / "package-lock.json"),
        ],
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert result.returncode == 0, f"trivy failed: {result.stderr}"
    report = json.loads(result.stdout)
    findings = _findings(report, "the frontend lockfile")
    assert not findings, (
        f"Trivy found {len(findings)} HIGH/CRITICAL vulns in the frontend lockfile: "
        f"{[(v.get('PkgName'), v.get('VulnerabilityID')) for v in findings[:5]]}"
    )


@pytest.mark.docker
@pytest.mark.slow
def test_sbom_generates_valid_spdx(built_image: str) -> None:
    """P0.9 — Syft generates a valid SPDX-JSON SBOM for the image.

    Verifies the *deliverable* (a parseable SBOM exists with the components
    we expect) rather than the *delivery mechanism* (cosign attestation in
    a registry). The latter is a release-time concern that lives in
    release.yml and is verified post-publish, not on every PR.

    Skipped locally when Syft isn't installed; CI installs it via
    `anchore/sbom-action`.
    """
    import shutil
    if shutil.which("syft") is None:
        pytest.skip("syft not installed on this host (CI installs it via anchore/sbom-action)")

    result = subprocess.run(
        ["syft", "scan", built_image, "-o", "spdx-json"],
        capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, f"syft failed: {result.stderr[-1000:]}"

    sbom = json.loads(result.stdout)

    # Sanity check: SPDX format markers
    assert sbom.get("spdxVersion", "").startswith("SPDX-"), \
        f"unexpected SPDX version: {sbom.get('spdxVersion')!r}"
    assert isinstance(sbom.get("packages"), list), "no packages array in SBOM"
    assert len(sbom["packages"]) > 0, "SBOM contains zero packages"

    # Verify our key components are catalogued. Match against package names
    # case-insensitively to survive ecosystem-specific naming differences.
    pkg_names = {pkg.get("name", "").lower() for pkg in sbom["packages"]}
    assert "fastapi" in pkg_names, \
        f"fastapi not catalogued (have {sorted(pkg_names)[:10]}...)"


@pytest.mark.docker
def test_release_workflow_signs_with_cosign() -> None:
    """P0.10 — release.yml is configured to sign + attest + self-verify.

    The original test invoked `cosign verify` on `built_image`, which can
    only work post-publish (cosign queries the registry's tlog). PR-time
    CI doesn't push, so the only meaningful PR-side gate is a static check
    of release.yml. The actual signature verification is enforced inside
    release.yml itself (the 'Verify signature (release self-test)' step
    fails the release if the signature doesn't verify).
    """
    release_yml = REPO_ROOT / ".github" / "workflows" / "release.yml"
    content = release_yml.read_text()

    assert "sigstore/cosign-installer" in content, \
        "release.yml does not install cosign"

    assert "cosign sign" in content, \
        "release.yml does not invoke `cosign sign`"

    # Keyless = no --key argument anywhere on the sign line(s).
    sign_command_lines = [
        line for line in content.splitlines()
        if "cosign sign" in line and "--key" in line
    ]
    assert not sign_command_lines, \
        f"cosign sign appears to use a key (not keyless): {sign_command_lines}"

    assert "cosign verify" in content, \
        "release.yml does not verify the signature post-sign (self-test)"

    assert "id-token: write" in content, \
        "release.yml lacks `id-token: write` permission required for cosign keyless"

    assert "cosign attest" in content, \
        "release.yml does not attach an SBOM attestation"


@pytest.mark.docker
def test_pip_absent_from_final_image(built_image: str) -> None:
    """PFactory#679 — pip must not ship in the runtime image.

    The two HIGH Trivy findings this pins (msgpack 1.1.2 GHSA-6v7p-g79w-8964,
    setuptools 70.3.0 CVE-2025-47273) were pip 26.2.1's own vendored copies
    (``pip/_vendor/vendor.txt``), not project dependencies — no requirements
    pin can reach them and no released pip clears them. pip is build-time-only
    in this image, so the remediation is removal, and this test is the pin
    that stops a future base-image bump silently reintroducing it.
    """
    probe = (
        "pips=$(find /usr/lib /home/projects/MagesticAI/.venv "
        "-maxdepth 4 -name 'pip' -type d 2>/dev/null | wc -l); "
        'echo "pip_dirs=$pips"; '
        "/home/projects/MagesticAI/.venv/bin/python -m pip --version 2>&1; "
        'echo "venv_pip_rc=$?"'
    )
    result = docker_run(built_image, "sh", "-c", probe, timeout=30)
    assert result.returncode == 0, f"probe container failed: {result.stderr}"
    # The probe must have measured something: both markers present, or the
    # shell died and this test would otherwise pass on empty output.
    assert "pip_dirs=" in result.stdout and "venv_pip_rc=" in result.stdout, (
        f"probe produced no measurement:\n{result.stdout}\n{result.stderr}"
    )
    assert "pip_dirs=0" in result.stdout, (
        f"a pip package directory still ships in the image:\n{result.stdout}"
    )
    assert "venv_pip_rc=0" not in result.stdout, (
        f"`python -m pip` still works in the venv:\n{result.stdout}"
    )


@pytest.mark.docker
@pytest.mark.slow
def test_runtime_npm_archives_and_openssl(built_image: str) -> None:
    """Exercise the shipped archive consumers and OpenSSL libraries offline."""
    result = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "--entrypoint",
            "/bin/sh",
            built_image,
            "-ec",
            r"""
work=$(mktemp -d)
cd "$work"
export npm_config_cache="$work/npm-cache"
npm_offline() {
    npm --offline --ignore-scripts --no-audit "$@"
}
reject_npm() {
    expected=$1
    shift
    if npm_offline "$@" > error.log 2>&1; then
        echo "Expected npm $* to fail with $expected" >&2
        exit 1
    fi
    grep -F "npm error code $expected" error.log || { cat error.log >&2; exit 1; }
}

mkdir -p package/include/node project
cat > package/package.json <<'JSON'
{"name":"fixture-pack","version":"1.0.0","main":"index.js","bin":{"fixture-pack":"cli.js"}}
JSON
printf 'module.exports = 1738\n' > package/index.js
printf '#!/usr/bin/env node\nconsole.log(require("./index.js"))\n' > package/cli.js
printf '#define FIXTURE_HEADER 1738\n' > package/include/node/node.h
tarball="$work/fixture-pack-1.0.0.tgz"
npm_offline pack ./package --json > pack.json
node <<'JS'
const assert = require('node:assert/strict')
const [pack] = require('./pack.json')
assert.equal(pack.filename, 'fixture-pack-1.0.0.tgz')
assert.deepEqual(pack.files.map(file => file.path).sort(),
  ['cli.js', 'include/node/node.h', 'index.js', 'package.json'])
assert.equal(pack.files.find(file => file.path === 'cli.js').mode & 0o111, 0o111)
JS

cd project
cat > package.json <<'JSON'
{"name":"fixture-project","dependencies":{"fixture-pack":"file:../fixture-pack-1.0.0.tgz"}}
JSON
npm_offline install --package-lock-only
test ! -e node_modules/fixture-pack
npm_offline ci --cache "$work/ci-cache"
test -x node_modules/fixture-pack/cli.js
test "$(node_modules/.bin/fixture-pack)" = 1738
node -e 'require("node:assert/strict").equal(require("fixture-pack"), 1738)'
node --input-type=module -e '
import assert from "node:assert/strict"
import value from "fixture-pack"
assert.equal(value, 1738)
'

# The installed directory exercises libnpmdiff's node_modules tar writer.
cp -R "$work/package" "$work/package-v2"
sed 's/1\.0\.0/2.0.0/' "$work/package/package.json" > "$work/package-v2/package.json"
printf 'module.exports = 1739\n' > "$work/package-v2/index.js"
npm_offline diff --diff="file:$PWD/node_modules/fixture-pack" \
    --diff="file:$work/package-v2" --color=false -- index.js > diff.txt
grep -Fx -- '-module.exports = 1738' diff.txt
grep -Fx -- '+module.exports = 1739' diff.txt

node <<'JS'
const fs = require('node:fs')
const lock = require('./package-lock.json')
lock.packages['node_modules/fixture-pack'].integrity =
  'sha512-' + Buffer.alloc(64).toString('base64')
fs.writeFileSync('package-lock.json', JSON.stringify(lock))
JS
reject_npm EINTEGRITY ci --cache "$work/integrity-cache"
test ! -e node_modules/fixture-pack/package.json

cd "$work"
mkdir invalid-project
printf 'ordinary text, not a tar archive\n' > invalid.tgz
cd invalid-project
reject_npm TAR_BAD_ARCHIVE install ../invalid.tgz
test ! -e node_modules
cd "$work"

npm_root=/usr/local/lib/node_modules/npm
node "$npm_root/node_modules/node-gyp/bin/node-gyp.js" install \
    --tarball="$tarball" --devdir="$work/headers"
node_version=$(node -p 'process.versions.node')
cmp package/include/node/node.h "headers/$node_version/include/node/node.h"
test ! -e "headers/$node_version/index.js"

node --input-type=module - "$npm_root" "$tarball" <<'JS'
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { createReadStream, existsSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const [, , npmRoot, tarball] = process.argv
const npm = createRequire(npmRoot + '/package.json')
const archive = readFileSync(tarball)

// Replace only the network response so npm still reads and lists the manifest.
const stageId = '123e4567-e89b-42d3-a456-426614174000'
const registryFetch = npm.resolve('npm-registry-fetch')
npm(registryFetch)
npm.cache[registryFetch].exports = async path => {
  assert.equal(path, `/-/stage/${stageId}/tarball`)
  return { arrayBuffer: async () => archive }
}
const StageDownload = npm('./lib/commands/stage/download.js')
const stage = new StageDownload({
  config: { validate() {}, get: key => key === 'json' },
  flatOptions: {},
})
let staged
process.once('output', (level, packages) => {
  assert.equal(level, 'buffer')
  staged = packages['fixture-pack']
})
await stage.exec([stageId])
assert.equal(staged?.version, '1.0.0')
assert.deepEqual(staged.files, JSON.parse(readFileSync('pack.json'))[0].files)
assert.deepEqual(readFileSync(`fixture-pack-1.0.0-${stageId}.tgz`), archive)

// node-gyp still hashes and extracts the streamed body itself.
const downloadPath = npm.resolve('node-gyp/lib/download.js')
npm(downloadPath)
let checksum = createHash('sha256').update(archive).digest('hex')
const version = process.versions.node
const headerArchive = `node-v${version}-headers.tar.gz`
npm.cache[downloadPath].exports.download = async (_gyp, url) => {
  const filename = new URL(url).pathname.split('/').pop()
  if (filename === 'SHASUMS256.txt') {
    return { status: 200, text: async () => `${checksum}  ${headerArchive}\n` }
  }
  assert.equal(filename, headerArchive)
  return { status: 200, body: createReadStream(tarball) }
}
const nodeGyp = npm('node-gyp')
function installHeaders(dir) {
  const gyp = nodeGyp()
  gyp.devDir = process.cwd() + '/' + dir
  gyp.opts = { 'dist-url': 'https://fixture.invalid/' }
  return gyp.commands.install([])
}
await installHeaders('streamed-headers')
const header = `${version}/include/node/node.h`
assert.deepEqual(readFileSync('streamed-headers/' + header),
  readFileSync('package/include/node/node.h'))
assert.equal(existsSync(`streamed-headers/${version}/index.js`), false)
checksum = '0'.repeat(64)
await assert.rejects(installHeaders('bad-headers'), /local checksum .* not match remote/)
assert.equal(existsSync('bad-headers/' + header), false)

// Model a file disappearing between packlist enumeration and archive creation.
const packlist = npm.resolve('npm-packlist')
npm(packlist)
npm.cache[packlist].exports = async () => ['package.json', 'missing.js']
await assert.rejects(npm('pacote').tarball('file:' + process.cwd() + '/package', {
  Arborist: npm('@npmcli/arborist'),
  cache: process.env.npm_config_cache,
  ignoreScripts: true,
}), { code: 'ENOENT' })
JS

mkdir failed-pack
chmod 000 package/index.js
reject_npm EACCES pack ./package --pack-destination "$work/failed-pack"
test ! -e failed-pack/fixture-pack-1.0.0.tgz

apk info -e 'openssl-4.0-libcrypto>=4.0.4-r0' 'openssl-4.0-libssl>=4.0.4-r0'
curl --version | grep -F 'OpenSSL/'
python -c 'import ssl; assert ssl.OPENSSL_VERSION.startswith("OpenSSL "); ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)'
""",
        ],
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert result.returncode == 0, (
        f"Offline runtime checks failed (exit {result.returncode}):\n"
        f"{result.stdout}\n{result.stderr}"
    )
