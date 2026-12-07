#!/usr/bin/env python3
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

root = Path(__file__).resolve().parent.parent
image = os.environ.get('TYPESCRIPT_TEST_IMAGE', 'local/typescript-quality-verification')
docker = shutil.which('docker')
id_command = shutil.which('id')
if not docker or not id_command:
    raise SystemExit('Docker and id are required')
image_id = subprocess.check_output([docker, 'image', 'inspect', '--format', '{{.Id}}', image], text=True).strip()
if not image_id.startswith('sha256:') or len(image_id) != 71 or any(c not in '0123456789abcdef' for c in image_id[7:]):
    raise SystemExit('test image has no immutable image ID')
pin = f'ghcr.io/example/typescript-quality-test@{image_id}'
with tempfile.TemporaryDirectory() as directory:
    tmp = Path(directory)
    tmp.chmod(0o755)
    central = tmp / 'central'
    scripts = central / 'scripts'
    scripts.mkdir(parents=True)
    (central / 'schemas').mkdir()
    runner = scripts / 'run-typescript-quality'
    runner.write_text((root / 'scripts/run-typescript-quality').read_text())
    runner.chmod(0o755)
    (scripts / 'typescript-quality-tools-image').write_text(pin + '\n')
    check = 'const fs=require("node:fs"),os=require("node:os");fs.writeFileSync(process.argv[1],JSON.stringify(os.userInfo()))'
    for name in ('typescript-quality-gate', 'typescript-mutation-gate'):
        gate = scripts / name
        gate.write_text(f'''#!/bin/sh
set -eu
exec node -e '{check}' "$2"
''')
        gate.chmod(0o755)
    service = tmp / 'service'
    service.mkdir(mode=0o777)
    service.chmod(0o777)
    subprocess.run(['git', '-C', str(service), 'init', '-q'], check=True)
    (service / 'generate.mjs').write_text("import {userInfo} from 'node:os'; import {mkdirSync,chmodSync,writeFileSync} from 'node:fs'; const dest=process.argv[4]; mkdirSync(dest); chmodSync(dest,0o777); writeFileSync(dest+'/identity.json', JSON.stringify(userInfo()));\n")
    output = tmp / 'output'
    output.mkdir(mode=0o777)
    output.chmod(0o777)
    bindir = tmp / 'bin'
    bindir.mkdir()
    docker_shim = bindir / 'docker'
    docker_shim.write_text('''#!/bin/bash
set -euo pipefail
if [[ ${1-} == pull ]]; then
  [[ ${2-} == "$TEST_PIN" ]]
  exit
fi
args=("$@")
for i in "${!args[@]}"; do
  if [[ ${args[$i]} == "$TEST_PIN" ]]; then args[$i]=$TEST_IMAGE; fi
done
exec "$REAL_DOCKER" "${args[@]}"
''')
    docker_shim.chmod(0o755)
    id_shim = bindir / 'id'
    id_shim.write_text('''#!/bin/bash
if [[ ${FORCE_TEST_UID:-0} == 1 ]]; then
  case ${1-} in -u) echo 23456; exit ;; -g) echo 23457; exit ;; esac
fi
exec "$REAL_ID" "$@"
''')
    id_shim.chmod(0o755)
    env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}", REAL_DOCKER=docker, REAL_ID=id_command,
               TEST_IMAGE=image_id, TEST_PIN=pin, QUALITY_SOURCE_REVISION='none',
               XDG_CACHE_HOME=str(tmp / 'cache'))
    for forced in (False, True):
        env['FORCE_TEST_UID'] = '1' if forced else '0'
        expected_uid, expected_gid = (23456, 23457) if forced else (os.getuid(), os.getgid())
        destination = output / f'generated-{expected_uid}'
        subprocess.run([str(runner), '--generate', str(service), str(destination), 'example-owner'], env=env, check=True)
        for label, command, result in (
            ('generate', None, destination / 'identity.json'),
            ('quality', [], output / f'quality-{expected_uid}.json'),
            ('mutation', ['--mutation'], output / f'mutation-{expected_uid}.json'),
        ):
            if command is not None:
                if forced:
                    result.touch()
                    result.chmod(0o666)
                subprocess.run([str(runner), *command, str(service), str(result)], env=env, check=True)
            info = json.loads(result.read_text())
            if (info['uid'], info['gid']) != (expected_uid, expected_gid):
                raise AssertionError(f'{label} returned incorrect user identity: {info}')
    print('Real container userInfo passed for generate, quality and mutation with host and arbitrary UID/GID')
