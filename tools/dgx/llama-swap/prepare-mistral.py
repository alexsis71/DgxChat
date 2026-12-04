"""Create the private Mistral replica from the pinned working profile."""
import json
import subprocess

ORIGINAL = 'mistral-small4-nvfp4'
NAME = 'mistral-small4-llama-swap'


def inspect(name):
    return json.loads(subprocess.check_output(['docker', 'inspect', name]))[0]


old = inspect(ORIGINAL)
conf = old['Config']
host = old['HostConfig']
assert not old['State']['Running'] and conf['Entrypoint'] == ['vllm']
assert host['NetworkMode'] == host['IpcMode'] == 'host'
assert host['DeviceRequests'][0]['Count'] == -1 and not host['Privileged']
args = list(conf['Cmd'])
assert args[args.index('--port') + 1] == '8002'
args[args.index('--port') + 1] = '18003'
args[args.index('--host') + 1] = '127.0.0.1'
cmd = ['docker', 'create', '--name', NAME, '--restart', 'no', '--network', 'host',
       '--ipc', 'host', '--gpus', 'all', '--shm-size', str(host['ShmSize']),
       '--entrypoint', 'vllm', '--workdir', conf['WorkingDir']]
for item in host['Ulimits']:
    cmd += ['--ulimit', f"{item['Name']}={item['Soft']}:{item['Hard']}"]
for option in host['SecurityOpt']:
    cmd += ['--security-opt', option]
for env in conf['Env']:
    cmd += ['--env', env]
for mount in old['Mounts']:
    assert mount['Type'] == 'bind'
    cmd += ['-v', mount['Source'] + ':' + mount['Destination'] + ('' if mount['RW'] else ':ro')]
subprocess.run([*cmd, old['Image'], *args], check=True)
